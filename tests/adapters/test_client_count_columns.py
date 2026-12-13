"""件数指定・指定時刻の列指向取得の仕様テスト。

recorded_values_by_count_columns・interpolated_values_by_count_columns・
interpolated_values_at_times_columns とそれぞれの iter_* について、疑似 AF SDK に対して PIValue 版と
同じ値になること、chunk_max_count・chunk_size で分けた取得が分けない取得と一致することを確かめる
（docs/large-data-retrieval-design.md の R14〜R16）。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from column_checks import assert_point_columns_match
from OSIsoft.AF.Asset import AFValueStatus
from OSIsoft.AF.PI import PIPoint, PIPointList, PIPointType

from afsdk_wrapper.adapters import InvalidArgumentError, PointDataError, PointNotFoundError
from afsdk_wrapper.adapters.client import PIClient
from afsdk_wrapper.core import (
    BoundaryType,
    PageType,
    PointColumns,
    PointError,
    PointErrorKind,
    PointValues,
    concat_point_columns,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)
TAGS = ["Plant.Flow", "Missing", "Plant.Broken", "Plant.Valve", "plant.flow"]


def at(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


def _flow_events() -> tuple[FakeEvent, ...]:
    """同じ時刻の複数の値（最大 3 件）・Bad・Questionable と注釈付き・置換を混ぜた 24 件の列。"""
    return (
        FakeEvent(at(0), 1.0),
        FakeEvent(at(10), 2.0),
        FakeEvent(at(20), 3.0),
        FakeEvent(at(30), 4.0),
        FakeEvent(at(30), 4.5, AFValueStatus.Good | AFValueStatus.Substituted),
        FakeEvent.system_state(at(30), "I/O Timeout"),
        FakeEvent(at(40), 5.0),
        FakeEvent(at(45), 6.0, AFValueStatus.Questionable | AFValueStatus.Annotated),
        FakeEvent(at(50), 7.0),
        FakeEvent(at(50), 7.5),
        FakeEvent(at(55), 8.0),
        FakeEvent(at(60), 9.0),
        FakeEvent(at(60), 9.5),
        FakeEvent(at(60), 9.75),
        FakeEvent(at(70), 10.0),
        FakeEvent(at(80), 11.0),
        FakeEvent(at(85), 12.0),
        FakeEvent(at(90), 13.0),
        FakeEvent(at(95), 14.0),
        FakeEvent(at(100), 15.0),
        FakeEvent(at(100), 15.5),
        FakeEvent(at(110), 16.0),
        FakeEvent(at(115), 16.5),
        FakeEvent(at(120), 17.0),
    )


@pytest.fixture
def client() -> PIClient:
    flow = FakePoint("Plant.Flow", PIPointType.Float64, events=_flow_events())
    valve = FakePoint(
        "Plant.Valve",
        PIPointType.Int32,
        step=True,
        events=tuple(FakeEvent(at(minute), minute // 15) for minute in range(0, 121, 15)),
    )
    broken = FakePoint("Plant.Broken", error="archive is offline")
    register_server("PIDA01", (flow, valve, broken), default=True)
    return PIClient.connect("PIDA01")


def _assert_bulk_matches(
    actual: Sequence[PointColumns | PointError], expected: Sequence[PointValues | PointError]
) -> None:
    assert len(actual) == len(expected)
    for actual_item, expected_item in zip(actual, expected, strict=True):
        if isinstance(expected_item, PointError):
            assert actual_item == expected_item
        else:
            assert isinstance(actual_item, PointColumns)
            assert_point_columns_match(actual_item, expected_item)


class TestRecordedValuesByCountColumns:
    @pytest.mark.parametrize(
        ("start", "forward"), [(0, True), (30, True), (120, False), (60, False)]
    )
    @pytest.mark.parametrize("count", [1, 5, 13, 100])
    def test_matches_point_values(
        self, client: PIClient, start: int, forward: bool, count: int
    ) -> None:
        expected = client.recorded_values_by_count("Plant.Flow", at(start), count, forward)
        actual = client.recorded_values_by_count_columns("Plant.Flow", at(start), count, forward)
        assert_point_columns_match(actual, expected)
        _assert_bulk_matches(
            client.recorded_values_by_count_columns(TAGS, at(start), count, forward),
            client.recorded_values_by_count(TAGS, at(start), count, forward),
        )

    def test_boundary_and_filter(self, client: PIClient) -> None:
        for boundary in (BoundaryType.INSIDE, BoundaryType.OUTSIDE, BoundaryType.INTERPOLATED):
            for include_filtered in (False, True):
                kwargs = {
                    "filter_expression": "'Plant.Flow' >= 5",
                    "include_filtered": include_filtered,
                }
                expected = client.recorded_values_by_count(
                    "Plant.Flow", at(25), 6, True, boundary, **kwargs
                )
                actual = client.recorded_values_by_count_columns(
                    "Plant.Flow", at(25), 6, True, boundary, **kwargs
                )
                assert_point_columns_match(actual, expected)

    @pytest.mark.parametrize(
        ("start", "forward"), [(0, True), (30, True), (120, False), (60, False)]
    )
    @pytest.mark.parametrize("count", [1, 3, 4, 7, 13, 23, 24, 100])
    @pytest.mark.parametrize("chunk_max_count", [4, 5, 7, 50])
    def test_chunked_matches_unsplit(
        self, client: PIClient, start: int, forward: bool, count: int, chunk_max_count: int
    ) -> None:
        expected = client.recorded_values_by_count_columns("Plant.Flow", at(start), count, forward)
        actual = client.recorded_values_by_count_columns(
            "Plant.Flow", at(start), count, forward, chunk_max_count=chunk_max_count
        )
        assert actual == expected
        expected_bulk = client.recorded_values_by_count_columns(TAGS, at(start), count, forward)
        actual_bulk = client.recorded_values_by_count_columns(
            TAGS, at(start), count, forward, chunk_max_count=chunk_max_count
        )
        assert actual_bulk == expected_bulk

    def test_chunked_with_filter(self, client: PIClient) -> None:
        expected = client.recorded_values_by_count_columns(
            ["Plant.Flow"], at(0), 12, filter_expression="'Plant.Flow' >= 4.5"
        )
        actual = client.recorded_values_by_count_columns(
            ["Plant.Flow"], at(0), 12, chunk_max_count=4, filter_expression="'Plant.Flow' >= 4.5"
        )
        assert actual == expected

    def test_final_request_completes_count_without_stall_check(self, client: PIClient) -> None:
        # 60 分の 3 件をまたいで残り 1 件の要求（出力済み 2 件 + 1 件 = 3 件 <= chunk_max_count）は
        # 同じ時刻の値だけでも完了する
        expected = client.recorded_values_by_count_columns("Plant.Flow", at(55), 3)
        actual = client.recorded_values_by_count_columns("Plant.Flow", at(55), 3, chunk_max_count=3)
        assert actual == expected
        assert actual.timestamps_us.tolist()[-2:] == expected.timestamps_us.tolist()[-2:]

    def test_stall_on_equal_timestamps_is_invalid_argument(self, client: PIClient) -> None:
        for tags in ("Plant.Flow", ["Plant.Flow"]):
            with pytest.raises(InvalidArgumentError, match="cursor cannot advance"):
                client.recorded_values_by_count_columns(
                    tags,  # type: ignore[arg-type]
                    at(55),
                    10,
                    chunk_max_count=3,
                )

    def test_iter_streams_pages(self, client: PIClient) -> None:
        chunks = list(
            client.iter_recorded_values_by_count_columns("Plant.Flow", at(0), 20, chunk_max_count=6)
        )
        # 2 回目以降の要求は前回末尾の時刻（出力済みの値を含む）から始まるため、新しい値は
        # 6 件より少なくなる。最後の要求は残り 3 件と出力済みの 1 件の 4 件だけを求める
        assert [len(chunk) for chunk in chunks] == [6, 3, 5, 3, 3]
        expected = client.recorded_values_by_count_columns("Plant.Flow", at(0), 20)
        assert concat_point_columns(chunks) == expected

    def test_iter_bulk_streams_first_pages_then_overflow(self, client: PIClient) -> None:
        items = list(
            client.iter_recorded_values_by_count_columns(
                ["Missing", "Plant.Flow", "Plant.Broken", "Plant.Valve"],
                at(0),
                8,
                chunk_max_count=5,
                page_type=PageType.EVENT_COUNT,
                page_size=3,
            )
        )
        names = [
            (item.point_name, len(item) if isinstance(item, PointColumns) else None)
            for item in items
        ]
        assert names == [
            ("Plant.Flow", 5),
            ("Plant.Broken", None),
            ("Plant.Valve", 5),
            ("Plant.Flow", 3),
            ("Plant.Valve", 3),
            ("Missing", None),
        ]

    def test_bulk_overflow_error_is_point_error(
        self, client: PIClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original = PIPoint.RecordedValuesByCount

        def fail_after_first_page(self_point: PIPoint, *args: object) -> object:
            if self_point.Name == "Plant.Flow":
                from OSIsoft.AF.PI import PIException

                raise PIException("connection lost")
            return original(self_point, *args)  # type: ignore[arg-type]

        tags = ["Plant.Flow", "Plant.Valve"]
        expected_valve = client.recorded_values_by_count_columns(tags, at(0), 8)[1]
        resolved = client.resolve_points(tags)
        stream = client.iter_recorded_values_by_count_columns(resolved, at(0), 8, chunk_max_count=5)
        first = next(stream)
        assert isinstance(first, PointColumns) and len(first) == 5
        monkeypatch.setattr(PIPoint, "RecordedValuesByCount", fail_after_first_page)
        rest = list(stream)
        assert rest[1] == PointError("Plant.Flow", PointErrorKind.DATA_ERROR, "connection lost")
        monkeypatch.undo()
        flow, valve = client.recorded_values_by_count_columns(resolved, at(0), 8, chunk_max_count=5)
        assert isinstance(flow, PointColumns) and len(flow) == 8
        assert valve == expected_valve

    def test_invalid_arguments(self, client: PIClient) -> None:
        for tags in ("Plant.Flow", ["Plant.Flow"]):
            for kwargs in (
                {"chunk_max_count": 0},
                {"chunk_max_count": 5, "include_filtered": True},
                {"chunk_max_count": 5, "boundary": BoundaryType.OUTSIDE},
                {"max_concurrency": 0},
            ):
                with pytest.raises(InvalidArgumentError):
                    client.recorded_values_by_count_columns(
                        tags,  # type: ignore[arg-type]
                        at(0),
                        5,
                        **kwargs,  # type: ignore[arg-type]
                    )
                with pytest.raises(InvalidArgumentError):
                    client.iter_recorded_values_by_count_columns(
                        tags,  # type: ignore[arg-type]
                        at(0),
                        5,
                        **kwargs,  # type: ignore[arg-type]
                    )
            with pytest.raises(InvalidArgumentError):
                client.recorded_values_by_count_columns(
                    tags,  # type: ignore[arg-type]
                    at(0),
                    0,
                )
        with pytest.raises(PointNotFoundError):
            client.recorded_values_by_count_columns("Missing", at(0), 5)
        with pytest.raises(PointDataError, match="archive is offline"):
            client.recorded_values_by_count_columns("Plant.Broken", at(0), 5, chunk_max_count=2)


class TestInterpolatedValuesByCountColumns:
    @pytest.mark.parametrize(("start", "end"), [(0, 120), (120, 0), (13, 77)])
    @pytest.mark.parametrize("count", [1, 2, 7, 50])
    def test_matches_point_values(self, client: PIClient, start: int, end: int, count: int) -> None:
        expected = client.interpolated_values_by_count("Plant.Flow", at(start), at(end), count)
        actual = client.interpolated_values_by_count_columns(
            "Plant.Flow", at(start), at(end), count
        )
        assert_point_columns_match(actual, expected)
        _assert_bulk_matches(
            client.interpolated_values_by_count_columns(TAGS, at(start), at(end), count),
            client.interpolated_values_by_count(TAGS, at(start), at(end), count),
        )

    def test_filter_and_iter(self, client: PIClient) -> None:
        kwargs = {"filter_expression": "'Plant.Flow' < 10", "include_filtered": True}
        expected = client.interpolated_values_by_count(["Plant.Flow"], at(0), at(120), 9, **kwargs)
        _assert_bulk_matches(
            client.interpolated_values_by_count_columns(
                ["Plant.Flow"], at(0), at(120), 9, **kwargs
            ),
            expected,
        )
        items = list(
            client.iter_interpolated_values_by_count_columns(
                ["Missing", "Plant.Valve", "Plant.Flow"], at(0), at(120), 5, page_size=1
            )
        )
        assert [item.point_name for item in items] == ["Plant.Valve", "Plant.Flow", "Missing"]
        single = list(
            client.iter_interpolated_values_by_count_columns("Plant.Valve", at(0), at(120), 5)
        )
        assert single == [items[0]]

    def test_invalid_arguments(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_by_count_columns("Plant.Flow", at(0), at(120), 0)
        with pytest.raises(InvalidArgumentError):
            client.iter_interpolated_values_by_count_columns(
                ["Plant.Flow"], at(0), at(120), 5, max_concurrency=65
            )
        with pytest.raises(PointDataError):
            client.interpolated_values_by_count_columns("Plant.Broken", at(0), at(120), 5)


def _times(minutes: Sequence[int]) -> list[datetime]:
    return [at(minute) for minute in minutes]


ASCENDING = [0, 5, 5, 12, 30, 30, 30, 47, 60, 61, 90, 100, 119, 120]


class TestInterpolatedValuesAtTimesColumns:
    @pytest.mark.parametrize(
        "minutes", [ASCENDING, ASCENDING[::-1], [45], []], ids=["asc", "desc", "one", "empty"]
    )
    def test_matches_point_values(self, client: PIClient, minutes: list[int]) -> None:
        times = _times(minutes)
        expected = client.interpolated_values_at_times("Plant.Flow", times)
        actual = client.interpolated_values_at_times_columns("Plant.Flow", times)
        assert_point_columns_match(actual, expected)
        _assert_bulk_matches(
            client.interpolated_values_at_times_columns(TAGS, times),
            client.interpolated_values_at_times(TAGS, times),
        )

    @pytest.mark.parametrize(
        "minutes", [ASCENDING, ASCENDING[::-1], [45], []], ids=["asc", "desc", "one", "empty"]
    )
    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 5, 14, 100])
    def test_chunked_matches_unsplit(
        self, client: PIClient, minutes: list[int], chunk_size: int
    ) -> None:
        times = _times(minutes)
        expected = client.interpolated_values_at_times_columns("Plant.Flow", times)
        actual = client.interpolated_values_at_times_columns(
            "Plant.Flow", times, chunk_size=chunk_size
        )
        assert actual == expected
        expected_bulk = client.interpolated_values_at_times_columns(TAGS, times)
        actual_bulk = client.interpolated_values_at_times_columns(
            TAGS, times, chunk_size=chunk_size
        )
        assert actual_bulk == expected_bulk

    def test_chunked_with_filter_and_time_strings(self, client: PIClient) -> None:
        times: list[datetime | str] = [at(0), "2026-01-01T00:30:00Z", at(45), at(90), at(120)]
        expected = client.interpolated_values_at_times_columns(
            ["Plant.Flow"], times, filter_expression="'Plant.Flow' > 3"
        )
        actual = client.interpolated_values_at_times_columns(
            ["Plant.Flow"], times, chunk_size=2, filter_expression="'Plant.Flow' > 3"
        )
        assert actual == expected

    def test_iter_streams_one_chunk_per_request(
        self, client: PIClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chunks = list(
            client.iter_interpolated_values_at_times_columns(
                "Plant.Flow", _times(ASCENDING), chunk_size=5
            )
        )
        assert [len(chunk) for chunk in chunks] == [5, 5, 4]
        calls: list[int] = []
        original = PIPointList.InterpolatedValuesAtTimes

        def spy(self_list: PIPointList, times: object, *args: object) -> object:
            calls.append(len(list(times)))  # type: ignore[call-overload]
            return original(self_list, times, *args)  # type: ignore[arg-type]

        monkeypatch.setattr(PIPointList, "InterpolatedValuesAtTimes", spy)
        items = list(
            client.iter_interpolated_values_at_times_columns(
                ["Plant.Valve", "Missing", "Plant.Flow"], _times(ASCENDING), chunk_size=6
            )
        )
        assert calls == [6, 6, 2]
        assert [item.point_name for item in items] == [
            "Plant.Valve",
            "Plant.Flow",
            "Plant.Valve",
            "Plant.Flow",
            "Plant.Valve",
            "Plant.Flow",
            "Missing",
        ]

    def test_not_monotonic(self, client: PIClient, monkeypatch: pytest.MonkeyPatch) -> None:
        times = _times([0, 30, 20, 40])
        calls: list[str] = []

        def forbidden(*args: object) -> object:
            calls.append("called")
            raise AssertionError("must not be called")

        # 分けない呼び出しは AF SDK の ArgumentException を InvalidArgumentError にする
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_at_times_columns("Plant.Flow", times)
        # chunk_size を指定すると、要求の前に列全体の単調性を Rust で検査する
        monkeypatch.setattr(PIPoint, "InterpolatedValuesAtTimes", forbidden)
        monkeypatch.setattr(PIPointList, "InterpolatedValuesAtTimes", forbidden)
        for tags in ("Plant.Flow", ["Plant.Flow"]):
            with pytest.raises(InvalidArgumentError, match="monotonic"):
                client.iter_interpolated_values_at_times_columns(
                    tags,  # type: ignore[arg-type]
                    times,
                    chunk_size=2,
                )
        assert calls == []

    def test_invalid_arguments(self, client: PIClient) -> None:
        times = _times(ASCENDING)
        for tags in ("Plant.Flow", ["Plant.Flow"]):
            for kwargs in (
                {"chunk_size": 0},
                {"chunk_size": 3, "include_filtered": True},
                {"max_concurrency": 0},
            ):
                with pytest.raises(InvalidArgumentError):
                    client.interpolated_values_at_times_columns(
                        tags,  # type: ignore[arg-type]
                        times,
                        **kwargs,  # type: ignore[arg-type]
                    )
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_at_times_columns("Plant.Flow", [datetime(2026, 1, 1)])
        with pytest.raises(PointDataError):
            client.interpolated_values_at_times_columns("Plant.Broken", times, chunk_size=3)

    @pytest.mark.parametrize("bad_times", ["YT", "2026-01-01T00:00:00Z", b"YT", bytearray(b"YT")])
    def test_rejects_bare_str_or_bytes_as_times(self, client: PIClient, bad_times: object) -> None:
        with pytest.raises(InvalidArgumentError, match="sequence"):
            client.interpolated_values_at_times("Plant.Flow", bad_times)  # type: ignore[arg-type]
        with pytest.raises(InvalidArgumentError, match="sequence"):
            client.interpolated_values_at_times_columns(
                "Plant.Flow",
                bad_times,  # type: ignore[arg-type]
            )
        with pytest.raises(InvalidArgumentError, match="sequence"):
            client.iter_interpolated_values_at_times_columns(
                ["Plant.Flow"],
                bad_times,  # type: ignore[arg-type]
            )

    def test_empty_chunk_consistency_between_by_count_and_at_times(self) -> None:
        empty = FakePoint("Plant.Empty", PIPointType.Float64, events=())
        register_server("PIDA_EMPTY", (empty,), default=True)
        client = PIClient.connect("PIDA_EMPTY")

        # 非分割時は 0 長の PointColumns を 1 回 yield する
        unsplit = list(client.iter_recorded_values_by_count_columns("Plant.Empty", at(0), 5))
        assert len(unsplit) == 1 and len(unsplit[0]) == 0
        unsplit_at = list(client.iter_interpolated_values_at_times_columns("Plant.Empty", []))
        assert len(unsplit_at) == 1 and len(unsplit_at[0]) == 0

        # 分割オプション指定時は空チャンクを yield せず、結合版は 0 長の PointColumns を返す
        assert (
            list(
                client.iter_recorded_values_by_count_columns(
                    "Plant.Empty", at(0), 5, chunk_max_count=2
                )
            )
            == []
        )
        assert (
            list(client.iter_interpolated_values_at_times_columns("Plant.Empty", [], chunk_size=2))
            == []
        )
        assert (
            len(client.interpolated_values_at_times_columns("Plant.Empty", [], chunk_size=2)) == 0
        )

    def test_parallel_at_times_does_not_prebuild_serial_chunks(
        self, client: PIClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from test_bridge_summary_and_count import _Step5ParallelFetcher

        from afsdk_wrapper.adapters import convert as convert_mod
        from afsdk_wrapper.adapters.bridge import set_parallel_fetcher

        fetcher = _Step5ParallelFetcher(batch_tags=1)
        set_parallel_fetcher(fetcher)

        calls: list[int] = []
        orig = convert_mod.af_time_list

        def spy_af_time_list(items: object) -> object:
            lst = orig(items)  # type: ignore[arg-type]
            calls.append(lst.Count)
            return lst

        monkeypatch.setattr(convert_mod, "af_time_list", spy_af_time_list)
        times = _times(ASCENDING)
        result = client.interpolated_values_at_times_columns(
            ["Plant.Flow"], times, chunk_size=2, max_concurrency=4
        )
        assert isinstance(result[0], PointColumns) and len(result[0]) == len(times)
        # 並列経路では全時刻 14 件の List[AFTime] を 1 回だけ作り、直列用 7 チャンクは作らない
        assert calls == [len(times)]
