"""C# ブリッジの Step 5 の経路（サマリーの CSR 一括パック・Step 5 の有界並列取得）のテスト。

ParallelBatchFetcher・ColumnExtractor と同じ契約のテスト用の実装を疑似 AF SDK の上に作り、
ブリッジ経由の結果が直列・Python の経路と一致すること、旧版の DLL（Step 5 のメソッドがない）では
直列の経路にフォールバックすることを確かめる（docs/csharp-bridge-design.md）。
"""

from __future__ import annotations

import itertools
import struct
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFValues
from OSIsoft.AF.PI import PIPageType, PIPagingConfiguration, PIPointList, PIPointType
from OSIsoft.AF.Time import AFTime
from System import Convert
from System.Collections.Generic import Dictionary, List
from test_bridge import (
    _build_fake_batch,
    _FakeBatchPackResult,
    _FakeParallelFetcher,
    _pack_af_values,
    _PrebuiltBatchReader,
)

from afsdk_wrapper.adapters import PointDataError, convert
from afsdk_wrapper.adapters import bridge as bridge_module
from afsdk_wrapper.adapters.bridge import (
    BatchColumnPackResultProtocol,
    BatchReaderProtocol,
    decode_summary_batch_pack,
    set_column_extractor,
    set_parallel_fetcher,
    set_summaries_stream_opener,
    set_summary_stream_opener,
    supports_parallel,
)
from afsdk_wrapper.adapters.client import PIClient
from afsdk_wrapper.core import (
    CalculationBasis,
    PointColumns,
    PointError,
    PointErrorKind,
    PointSummaryColumns,
    SummaryType,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)
TYPES = frozenset({SummaryType.AVERAGE, SummaryType.MINIMUM, SummaryType.COUNT})
TAGS = ["Plant.A", "Plant.Missing", "Plant.Err", "Plant.B", "plant.a"]


def at(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


@pytest.fixture
def client() -> PIClient:
    p_a = FakePoint(
        "Plant.A",
        PIPointType.Float64,
        events=tuple(FakeEvent(at(minute), float(minute % 37)) for minute in range(0, 600, 9)),
    )
    p_b = FakePoint(
        "Plant.B",
        PIPointType.Int32,
        step=True,
        events=tuple(FakeEvent(at(minute), minute // 50) for minute in range(0, 600, 25)),
    )
    p_err = FakePoint("Plant.Err", PIPointType.Float64, error="bad point")
    register_server("PIDA01", (p_a, p_b, p_err), default=True)
    return PIClient.connect("PIDA01")


class _FakeSummaryBatchPackResult(_FakeBatchPackResult):
    """EntryKeys（エントリーごとのサマリー種別）を持つサマリーの BatchColumnPackResult。"""

    def __init__(self, *, entry_keys: list[int], **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.EntryKeys = entry_keys


def _build_fake_summary_batch(
    window_index: int, results: list[object], *, single_value: bool
) -> _FakeSummaryBatchPackResult:
    """C# の AppendSummaries / AppendSummary と同じ規則で、1 タグを種別ごとのエントリーにする。"""
    point_names: list[str] = []
    entry_keys: list[int] = []
    offsets = [0]
    parts: tuple[list[bytes], list[bytes], list[bytes], list[bytes]] = ([], [], [], [])
    error_names: list[str] = []
    error_messages: list[str] = []
    for result in results:
        assert isinstance(result, Dictionary)
        error = convert.summary_error(result) if single_value else convert.summaries_error(result)
        if error is not None:
            error_names.append(error.point_name)
            error_messages.append(error.message)
            continue
        name = (
            convert.summary_point_name(result)
            if single_value
            else convert.summaries_point_name(result)
        )
        for pair in result:
            values = AFValues([pair.Value]) if single_value else pair.Value
            packed = _pack_af_values(values)
            point_names.append(name)
            entry_keys.append(Convert.ToInt32(pair.Key))
            for target, chunk in zip(
                parts,
                (
                    packed.TimestampsUsBytes,
                    packed.ValuesBytes,
                    packed.QualitiesBytes,
                    packed.FlagsBytes,
                ),
                strict=True,
            ):
                assert isinstance(chunk, bytes)
                target.append(chunk)
            offsets.append(offsets[-1] + packed.Count)
    return _FakeSummaryBatchPackResult(
        entry_keys=entry_keys,
        window_index=window_index,
        point_names=point_names,
        offsets=b"".join(struct.pack("<Q", offset) for offset in offsets),
        timestamps=b"".join(parts[0]),
        values=b"".join(parts[1]),
        qualities=b"".join(parts[2]),
        flags=b"".join(parts[3]),
        error_point_names=error_names,
        error_messages=error_messages,
        total_events=offsets[-1],
    )


class _LazySummaryReader:
    """IEnumerable<IDictionary<...>> を per_batch タグずつ遅延でパックするテスト用リーダー。"""

    def __init__(self, stream: Iterable[object], per_batch: int, *, single_value: bool) -> None:
        self._iter = iter(stream)
        self._per_batch = per_batch
        self._single_value = single_value
        self.dispose_calls = 0
        self.batches = 0

    def ReadNextBatch(self) -> BatchColumnPackResultProtocol | None:
        group = list(itertools.islice(self._iter, self._per_batch))
        if not group:
            return None
        self.batches += 1
        return _build_fake_summary_batch(0, group, single_value=self._single_value)

    def Dispose(self) -> None:
        self.dispose_calls += 1


class _Step5ParallelFetcher(_FakeParallelFetcher):
    """Step 5 で ParallelBatchFetcher に加えたメソッドの契約を疑似 AF SDK 上で再現する。"""

    def __init__(self, *, batch_tags: int = 2) -> None:
        super().__init__(batch_tags=batch_tags)
        self.step5_calls: list[tuple[str, int, int, int]] = []

    def _open(
        self,
        method: str,
        points: object,
        params: list[object],
        fetch: Callable[[PIPointList, object, PIPagingConfiguration], Iterable[object]],
        build_batch: Callable[[int, list[object]], BatchColumnPackResultProtocol],
        page_type: object,
        page_size: int,
        max_concurrency: int,
    ) -> BatchReaderProtocol:
        assert isinstance(points, PIPointList)
        assert isinstance(page_type, PIPageType)
        self.step5_calls.append((method, points.Count, len(params), max_concurrency))
        batches: list[BatchColumnPackResultProtocol] = []
        for index, param in enumerate(params):
            stream = list(fetch(points, param, PIPagingConfiguration(page_type, page_size)))
            for start in range(0, len(stream), self.batch_tags):
                batches.append(build_batch(index, stream[start : start + self.batch_tags]))
        reader = _PrebuiltBatchReader(batches)
        self.readers.append(reader)
        return reader

    @staticmethod
    def _values_batch(index: int, items: list[object]) -> BatchColumnPackResultProtocol:
        return _build_fake_batch(index, items)  # type: ignore[arg-type]

    def OpenSummariesParallel(
        self,
        points: object,
        time_ranges: object,
        duration: object,
        summary_types: object,
        basis: object,
        time_type: object,
        page_type: object,
        page_size: int,
        timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol:
        assert isinstance(time_ranges, List)
        return self._open(
            "summaries",
            points,
            list(time_ranges),
            lambda pts, r, paging: pts.Summaries(
                r, duration, summary_types, basis, time_type, paging
            ),
            lambda index, items: _build_fake_summary_batch(index, items, single_value=False),
            page_type,
            page_size,
            max_concurrency,
        )

    def OpenSummaryParallel(
        self,
        points: object,
        time_range: object,
        summary_types: object,
        basis: object,
        time_type: object,
        page_type: object,
        page_size: int,
        timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol:
        return self._open(
            "summary",
            points,
            [time_range],
            lambda pts, r, paging: pts.Summary(r, summary_types, basis, time_type, paging),
            lambda index, items: _build_fake_summary_batch(index, items, single_value=True),
            page_type,
            page_size,
            max_concurrency,
        )

    def OpenRecordedByCountParallel(
        self,
        points: object,
        start_time: object,
        count: int,
        forward: bool,
        boundary_type: object,
        filter_expression: str | None,
        include_filtered: bool,
        page_type: object,
        page_size: int,
        timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol:
        assert count > 0
        return self._open(
            "recorded_by_count",
            points,
            [start_time],
            lambda pts, start, paging: pts.RecordedValuesByCount(
                start, count, forward, boundary_type, filter_expression, include_filtered, paging
            ),
            self._values_batch,
            page_type,
            page_size,
            max_concurrency,
        )

    def OpenInterpolatedByCountParallel(
        self,
        points: object,
        time_range: object,
        number_of_values: int,
        filter_expression: str | None,
        include_filtered: bool,
        page_type: object,
        page_size: int,
        timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol:
        return self._open(
            "interpolated_by_count",
            points,
            [time_range],
            lambda pts, r, paging: pts.InterpolatedValuesByCount(
                r, number_of_values, filter_expression, include_filtered, paging
            ),
            self._values_batch,
            page_type,
            page_size,
            max_concurrency,
        )

    def OpenInterpolatedAtTimesParallel(
        self,
        points: object,
        times: object,
        times_per_chunk: int,
        filter_expression: str | None,
        include_filtered: bool,
        page_type: object,
        page_size: int,
        timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol:
        assert isinstance(times, List)
        all_times = list(times)
        assert all_times and times_per_chunk > 0
        chunks: list[object] = []
        for start in range(0, len(all_times), times_per_chunk):
            chunk = List[AFTime]()
            for time in all_times[start : start + times_per_chunk]:
                chunk.Add(time)
            chunks.append(chunk)
        return self._open(
            "at_times",
            points,
            chunks,
            lambda pts, chunk, paging: pts.InterpolatedValuesAtTimes(
                chunk, filter_expression, include_filtered, paging
            ),
            self._values_batch,
            page_type,
            page_size,
            max_concurrency,
        )


def _expected_results(client: PIClient) -> dict[str, object]:
    times = [at(minute) for minute in (0, 7, 7, 30, 61, 200, 333, 450, 599)]
    return {
        "summaries_single": client.summaries_columns(
            "Plant.A", at(0), at(600), timedelta(minutes=30), TYPES, window=timedelta(hours=2)
        ),
        "summaries_bulk": client.summaries_columns(
            TAGS, at(0), at(600), timedelta(minutes=30), TYPES, window=timedelta(hours=2)
        ),
        "summaries_event_weighted": client.summaries_columns(
            TAGS,
            at(600),
            at(0),
            timedelta(minutes=-30),
            TYPES,
            CalculationBasis.EVENT_WEIGHTED,
            window=timedelta(hours=1),
        ),
        "summary_bulk": client.summary_columns(TAGS, at(0), at(600), TYPES),
        "by_count_bulk": client.recorded_values_by_count_columns(TAGS, at(10), 20),
        "by_count_chunked": client.recorded_values_by_count_columns(
            TAGS, at(590), 30, forward=False, chunk_max_count=7
        ),
        "interp_by_count_bulk": client.interpolated_values_by_count_columns(
            TAGS, at(0), at(600), 13
        ),
        "at_times_single": client.interpolated_values_at_times_columns(
            "Plant.A", times, chunk_size=4
        ),
        "at_times_bulk": client.interpolated_values_at_times_columns(TAGS, times, chunk_size=4),
        "at_times_unsplit": client.interpolated_values_at_times_columns(TAGS, times),
    }


def _actual_results(client: PIClient, max_concurrency: int) -> dict[str, object]:
    times = [at(minute) for minute in (0, 7, 7, 30, 61, 200, 333, 450, 599)]
    return {
        "summaries_single": client.summaries_columns(
            "Plant.A",
            at(0),
            at(600),
            timedelta(minutes=30),
            TYPES,
            window=timedelta(hours=2),
            max_concurrency=max_concurrency,
        ),
        "summaries_bulk": client.summaries_columns(
            TAGS,
            at(0),
            at(600),
            timedelta(minutes=30),
            TYPES,
            window=timedelta(hours=2),
            max_concurrency=max_concurrency,
        ),
        "summaries_event_weighted": client.summaries_columns(
            TAGS,
            at(600),
            at(0),
            timedelta(minutes=-30),
            TYPES,
            CalculationBasis.EVENT_WEIGHTED,
            window=timedelta(hours=1),
            max_concurrency=max_concurrency,
        ),
        "summary_bulk": client.summary_columns(
            TAGS, at(0), at(600), TYPES, max_concurrency=max_concurrency
        ),
        "by_count_bulk": client.recorded_values_by_count_columns(
            TAGS, at(10), 20, max_concurrency=max_concurrency
        ),
        "by_count_chunked": client.recorded_values_by_count_columns(
            TAGS, at(590), 30, forward=False, chunk_max_count=7, max_concurrency=max_concurrency
        ),
        "interp_by_count_bulk": client.interpolated_values_by_count_columns(
            TAGS, at(0), at(600), 13, max_concurrency=max_concurrency
        ),
        "at_times_single": client.interpolated_values_at_times_columns(
            "Plant.A", times, chunk_size=4, max_concurrency=max_concurrency
        ),
        "at_times_bulk": client.interpolated_values_at_times_columns(
            TAGS, times, chunk_size=4, max_concurrency=max_concurrency
        ),
        "at_times_unsplit": client.interpolated_values_at_times_columns(
            TAGS, times, max_concurrency=max_concurrency
        ),
    }


def test_parallel_matches_sequential(client: PIClient) -> None:
    expected = _expected_results(client)
    fetcher = _Step5ParallelFetcher(batch_tags=1)
    set_parallel_fetcher(fetcher)
    assert all(
        supports_parallel(name)
        for name in (
            bridge_module.PARALLEL_SUMMARIES,
            bridge_module.PARALLEL_SUMMARY,
            bridge_module.PARALLEL_RECORDED_BY_COUNT,
            bridge_module.PARALLEL_INTERPOLATED_BY_COUNT,
            bridge_module.PARALLEL_INTERPOLATED_AT_TIMES,
        )
    )
    actual = _actual_results(client, max_concurrency=4)
    assert actual == expected
    assert fetcher.step5_calls == [
        ("summaries", 1, 5, 4),
        ("summaries", 3, 5, 4),
        ("summaries", 3, 10, 4),
        ("summary", 3, 1, 4),
        ("recorded_by_count", 3, 1, 4),
        ("recorded_by_count", 3, 1, 4),
        ("interpolated_by_count", 3, 1, 4),
        ("at_times", 1, 3, 4),
        ("at_times", 3, 3, 4),
        ("at_times", 3, 1, 4),
    ]
    assert all(reader.dispose_calls == 1 for reader in fetcher.readers)


def test_old_bridge_without_step5_methods_falls_back_to_serial(client: PIClient) -> None:
    expected = _expected_results(client)
    fetcher = _FakeParallelFetcher(batch_tags=1)
    set_parallel_fetcher(fetcher)
    assert supports_parallel(bridge_module.PARALLEL_SUMMARIES) is False
    assert supports_parallel("OpenRecordedParallel") is True
    assert _actual_results(client, max_concurrency=4) == expected
    assert fetcher.calls == []
    # max_concurrency=1 では Step 5 のメソッドがあっても並列取得を使わない
    step5 = _Step5ParallelFetcher()
    set_parallel_fetcher(step5)
    assert _actual_results(client, max_concurrency=1) == expected
    assert step5.step5_calls == []


def test_parallel_single_tag_errors_and_lazy_open(client: PIClient) -> None:
    fetcher = _Step5ParallelFetcher(batch_tags=1)
    set_parallel_fetcher(fetcher)
    with pytest.raises(PointDataError, match="bad point"):
        client.summaries_columns(
            "Plant.Err",
            at(0),
            at(600),
            timedelta(minutes=30),
            TYPES,
            window=timedelta(hours=1),
            max_concurrency=2,
        )
    with pytest.raises(PointDataError, match="bad point"):
        client.interpolated_values_at_times_columns(
            "Plant.Err", [at(0), at(1), at(2)], chunk_size=1, max_concurrency=2
        )
    stream = client.iter_summary_columns(
        ["Plant.A", "Plant.B"], at(0), at(600), TYPES, max_concurrency=3
    )
    assert [call[0] for call in fetcher.step5_calls] == ["summaries", "at_times"]
    first = next(stream)
    assert isinstance(first, PointSummaryColumns)
    assert fetcher.step5_calls[-1] == ("summary", 2, 1, 3)
    stream.close()  # type: ignore[attr-defined]
    assert fetcher.readers[-1].dispose_calls == 1
    # 空の時刻の列は C# の並列取得に渡さず、直列で 1 回だけ呼ぶ
    assert client.interpolated_values_at_times_columns(
        ["Plant.A"], [], chunk_size=2, max_concurrency=2
    ) == client.interpolated_values_at_times_columns(["Plant.A"], [])
    assert fetcher.step5_calls[-1][0] == "summary"


def test_summary_csr_batch_streams_match_python_path(client: PIClient) -> None:
    expected_summaries = client.summaries_columns(
        TAGS, at(0), at(600), timedelta(minutes=30), TYPES, window=timedelta(hours=5)
    )
    expected_summary = client.summary_columns(TAGS, at(0), at(600), TYPES)
    readers: list[_LazySummaryReader] = []

    def opener(single_value: bool) -> Callable[[object, int, int], BatchReaderProtocol]:
        def open_stream(stream: object, max_tags: int, max_events: int) -> BatchReaderProtocol:
            assert max_tags > 0 and max_events > 0
            reader = _LazySummaryReader(stream, 2, single_value=single_value)  # type: ignore[arg-type]
            readers.append(reader)
            return reader

        return open_stream

    set_summaries_stream_opener(opener(False))
    set_summary_stream_opener(opener(True))
    assert (
        client.summaries_columns(
            TAGS, at(0), at(600), timedelta(minutes=30), TYPES, window=timedelta(hours=5)
        )
        == expected_summaries
    )
    assert client.summary_columns(TAGS, at(0), at(600), TYPES) == expected_summary
    assert len(readers) == 3
    # 1 窓目は 3 タグ（2 バッチ）、2 窓目は失敗済みの Plant.Err を除いた 2 タグ（1 バッチ）、
    # summary_columns は 3 タグ（2 バッチ）
    assert [reader.batches for reader in readers] == [2, 1, 2]
    assert all(reader.dispose_calls == 1 for reader in readers)

    stream: Iterator[object] = client.iter_summary_columns(TAGS, at(0), at(600), TYPES)
    first = next(stream)
    assert isinstance(first, PointSummaryColumns)
    stream.close()  # type: ignore[attr-defined]
    assert readers[-1].dispose_calls == 1


def test_summaries_conversion_uses_column_extractor_per_type(client: PIClient) -> None:
    expected = client.summaries_columns("Plant.A", at(0), at(600), "30m", TYPES)
    expected_bulk = client.summaries_columns(TAGS, at(0), at(600), "30m", TYPES)
    calls: list[int] = []

    def counting_extractor(values: object) -> object:
        assert isinstance(values, AFValues)
        calls.append(values.Count)
        return _pack_af_values(values)

    set_column_extractor(counting_extractor)  # type: ignore[arg-type]
    assert client.summaries_columns("Plant.A", at(0), at(600), "30m", TYPES) == expected
    assert calls == [20, 20, 20]
    assert client.summaries_columns(TAGS, at(0), at(600), "30m", TYPES) == expected_bulk
    assert len(calls) == 3 + 6


def test_decode_summary_batch_pack_requires_entry_keys() -> None:
    plain = _FakeBatchPackResult(
        window_index=0,
        point_names=[],
        offsets=b"\0" * 8,
        timestamps=b"",
        values=b"",
        qualities=b"",
        flags=b"",
        error_point_names=["Plant.Err"],
        error_messages=["bad point"],
        total_events=0,
    )
    with pytest.raises(TypeError, match="EntryKeys"):
        decode_summary_batch_pack(plain)
    summary_batch = _FakeSummaryBatchPackResult(
        entry_keys=[],
        window_index=0,
        point_names=[],
        offsets=b"\0" * 8,
        timestamps=b"",
        values=b"",
        qualities=b"",
        flags=b"",
        error_point_names=["Plant.Err"],
        error_messages=["bad point"],
        total_events=0,
    )
    assert decode_summary_batch_pack(summary_batch) == (
        (),
        (PointError("Plant.Err", PointErrorKind.DATA_ERROR, "bad point"),),
    )


def test_bulk_summary_errors_on_any_type_are_point_errors(client: PIClient) -> None:
    # 一括取得の PI Point 単位のエラーは要求した各種別の結果になり、1 件の PointError にまとめる
    results = client.summaries_columns(["Plant.Err", "Plant.B"], at(0), at(600), "1h", TYPES)
    assert results[0] == PointError("Plant.Err", PointErrorKind.DATA_ERROR, "bad point")
    assert isinstance(results[1], PointSummaryColumns)
    assert set(results[1].summaries) == set(TYPES)
    assert all(isinstance(columns, PointColumns) for columns in results[1].summaries.values())
