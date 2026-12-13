"""サマリーの列指向取得（summaries_columns / summary_columns とそれぞれの iter_*）の仕様テスト。

疑似 AF SDK に対して、時間窓で分けた取得が分けない取得と一致すること、PIValue 版の summaries /
summary と同じ値になること、一括版の summary が PIPointList.Summary を 1 回だけ呼ぶことを確かめる
（docs/large-data-retrieval-design.md の R12・R13）。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from column_checks import assert_summary_columns_match
from OSIsoft.AF.Asset import AFValueStatus
from OSIsoft.AF.PI import PIPointList, PIPointType

from afsdk_wrapper.adapters import InvalidArgumentError, PointDataError, PointNotFoundError
from afsdk_wrapper.adapters.client import PIClient
from afsdk_wrapper.core import (
    CalculationBasis,
    PageType,
    PointError,
    PointErrorKind,
    PointSummaries,
    PointSummaryColumns,
    SummaryType,
    TimestampCalculation,
    concat_point_summary_columns,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)
TYPES = frozenset(
    {
        SummaryType.TOTAL,
        SummaryType.AVERAGE,
        SummaryType.MINIMUM,
        SummaryType.MAXIMUM,
        SummaryType.COUNT,
        SummaryType.PERCENT_GOOD,
    }
)
ALL_BASES = (
    CalculationBasis.TIME_WEIGHTED,
    CalculationBasis.EVENT_WEIGHTED,
    CalculationBasis.TIME_WEIGHTED_CONTINUOUS,
    CalculationBasis.TIME_WEIGHTED_DISCRETE,
    CalculationBasis.EVENT_WEIGHTED_EXCLUDE_MOST_RECENT_EVENT,
    CalculationBasis.EVENT_WEIGHTED_EXCLUDE_EARLIEST_EVENT,
    CalculationBasis.EVENT_WEIGHTED_INCLUDE_BOTH_ENDS,
)
EVENT_WEIGHTED_BASES = (
    CalculationBasis.EVENT_WEIGHTED,
    CalculationBasis.EVENT_WEIGHTED_EXCLUDE_MOST_RECENT_EVENT,
    CalculationBasis.EVENT_WEIGHTED_EXCLUDE_EARLIEST_EVENT,
    CalculationBasis.EVENT_WEIGHTED_INCLUDE_BOTH_ENDS,
)


def at(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


def _flow_events() -> tuple[FakeEvent, ...]:
    """7 分ごとの値に、同じ時刻の複数の値・Bad・Questionable と注釈付き・置換を混ぜた列。"""
    events: list[FakeEvent] = []
    for index in range(0, 100):
        minute = index * 7
        events.append(FakeEvent(at(minute), float((index * 13) % 17) + 0.25))
        if index % 11 == 0:
            events.append(FakeEvent(at(minute), float(index) + 0.5))
        if index % 9 == 4:
            events.append(FakeEvent.system_state(at(minute + 1), "I/O Timeout"))
        if index % 13 == 6:
            events.append(
                FakeEvent(
                    at(minute + 2),
                    float(index),
                    AFValueStatus.Questionable | AFValueStatus.Annotated,
                )
            )
        if index % 17 == 3:
            events.append(
                FakeEvent(at(minute + 3), 1.0, AFValueStatus.Good | AFValueStatus.Substituted)
            )
    return tuple(events)


@pytest.fixture
def client() -> PIClient:
    flow = FakePoint("Plant.Flow", PIPointType.Float64, events=_flow_events())
    valve = FakePoint(
        "Plant.Valve",
        PIPointType.Int32,
        step=True,
        events=tuple(FakeEvent(at(minute), (minute // 45) % 2) for minute in range(0, 700, 45)),
    )
    broken = FakePoint("Plant.Broken", error="archive is offline")
    register_server("PIDA01", (flow, valve, broken), default=True)
    return PIClient.connect("PIDA01")


class TestSummariesColumns:
    def test_single_matches_point_summaries(self, client: PIClient) -> None:
        for basis in ALL_BASES:
            for timestamp in (
                TimestampCalculation.AUTO,
                TimestampCalculation.EARLIEST_TIME,
                TimestampCalculation.MOST_RECENT_TIME,
            ):
                expected = client.summaries(
                    "Plant.Flow", at(0), at(600), "30m", TYPES, basis, timestamp
                )
                actual = client.summaries_columns(
                    "plant.flow", at(0), at(600), "30m", TYPES, basis, timestamp
                )
                assert isinstance(actual, PointSummaryColumns)
                assert_summary_columns_match(actual, expected)

    def test_bulk_matches_point_summaries(self, client: PIClient) -> None:
        tags = ["Plant.Valve", "Missing", "Plant.Broken", "Plant.Flow", "plant.valve"]
        expected = client.summaries(tags, at(0), at(600), timedelta(minutes=45), TYPES)
        actual = client.summaries_columns(tags, at(0), at(600), timedelta(minutes=45), TYPES)
        assert len(actual) == len(expected) == 5
        for actual_item, expected_item in zip(actual, expected, strict=True):
            if isinstance(expected_item, PointError):
                assert actual_item == expected_item
            else:
                assert isinstance(actual_item, PointSummaryColumns)
                assert_summary_columns_match(actual_item, expected_item)
        assert actual[2] == PointError(
            "Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline"
        )

    @pytest.mark.parametrize("basis", ALL_BASES, ids=lambda basis: basis.value)
    @pytest.mark.parametrize("descending", [False, True], ids=["ascending", "descending"])
    @pytest.mark.parametrize("window_minutes", [60, 90, 210, 270, 600, 900])
    def test_window_matches_unsplit(
        self, client: PIClient, basis: CalculationBasis, descending: bool, window_minutes: int
    ) -> None:
        # 615 分は 30 分の倍数でないため、端数の区間と短い最後の窓（イベント重み付けでは結合）が出る
        start, end = (at(615), at(0)) if descending else (at(0), at(615))
        duration = timedelta(minutes=-30 if descending else 30)
        window = timedelta(minutes=window_minutes)
        expected = client.summaries_columns("Plant.Flow", start, end, duration, TYPES, basis)
        actual = client.summaries_columns(
            "Plant.Flow", start, end, duration, TYPES, basis, window=window
        )
        assert actual == expected
        tags = ["Plant.Flow", "Missing", "Plant.Broken", "Plant.Valve"]
        expected_bulk = client.summaries_columns(tags, start, end, duration, TYPES, basis)
        actual_bulk = client.summaries_columns(
            tags, start, end, duration, TYPES, basis, window=window
        )
        assert actual_bulk == expected_bulk

    @pytest.mark.parametrize(
        "timestamp",
        [TimestampCalculation.AUTO, TimestampCalculation.MOST_RECENT_TIME],
        ids=lambda timestamp: timestamp.value,
    )
    def test_window_keeps_equal_timestamps_of_adjacent_intervals(
        self, client: PIClient, timestamp: TimestampCalculation
    ) -> None:
        # AUTO の Minimum / Maximum は実際のイベント時刻を返し、隣り合う区間で同じ時刻になりうる。
        # 窓の結合で時刻による重複除去をしないため、分割しない結果と一致する
        types = frozenset({SummaryType.MINIMUM, SummaryType.MAXIMUM, SummaryType.TOTAL})
        expected = client.summaries_columns(
            "Plant.Valve", at(0), at(600), "15m", types, timestamp=timestamp
        )
        actual = client.summaries_columns(
            "Plant.Valve",
            at(0),
            at(600),
            timedelta(minutes=15),
            types,
            timestamp=timestamp,
            window=timedelta(minutes=45),
        )
        assert actual == expected

    def test_iter_streams_one_chunk_per_window(self, client: PIClient) -> None:
        duration = timedelta(minutes=30)
        window = timedelta(minutes=120)
        chunks = list(
            client.iter_summaries_columns(
                "Plant.Flow", at(0), at(600), duration, TYPES, window=window
            )
        )
        assert len(chunks) == 5
        assert all(isinstance(chunk, PointSummaryColumns) for chunk in chunks)
        assert [len(chunk.summaries[SummaryType.AVERAGE]) for chunk in chunks] == [4, 4, 4, 4, 4]
        expected = client.summaries_columns("Plant.Flow", at(0), at(600), duration, TYPES)
        assert concat_point_summary_columns(chunks) == expected

    def test_iter_bulk_streams_window_major_and_missing_last(
        self, client: PIClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        queried_counts: list[int] = []
        original = PIPointList.Summaries

        def spy(self_list: PIPointList, *args: object) -> object:
            queried_counts.append(self_list.Count)
            return original(self_list, *args)  # type: ignore[arg-type]

        monkeypatch.setattr(PIPointList, "Summaries", spy)
        items = list(
            client.iter_summaries_columns(
                ["Missing", "Plant.Broken", "Plant.Flow"],
                at(0),
                at(600),
                timedelta(minutes=30),
                TYPES,
                window=timedelta(minutes=300),
                page_type=PageType.EVENT_COUNT,
                page_size=10,
            )
        )
        names = [item.point_name for item in items]
        assert names == ["Plant.Broken", "Plant.Flow", "Plant.Flow", "Missing"]
        assert queried_counts == [2, 1]
        assert isinstance(items[0], PointError) and items[0].kind is PointErrorKind.DATA_ERROR
        assert isinstance(items[-1], PointError) and items[-1].kind is PointErrorKind.NOT_FOUND

    def test_iter_is_lazy_and_validates_at_call_time(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            client.iter_summaries_columns(
                "Plant.Flow", at(0), at(600), "30m", TYPES, window=timedelta(minutes=60)
            )
        with pytest.raises(InvalidArgumentError):
            client.iter_summaries_columns(["Plant.Flow"], at(0), at(600), "30m", TYPES, page_size=0)
        with pytest.raises(PointNotFoundError):
            client.iter_summaries_columns("Missing", at(0), at(600), "30m", TYPES)
        stream = client.iter_summaries_columns("Plant.Broken", at(0), at(600), "30m", TYPES)
        with pytest.raises(PointDataError, match="archive is offline"):
            next(stream)

    def test_empty_bulk_and_no_found_points(self, client: PIClient) -> None:
        missing = PointError("Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing")
        assert client.summaries_columns([], at(0), at(600), "30m", TYPES) == ()
        assert client.summaries_columns(["Missing"], at(0), at(600), "30m", TYPES) == (missing,)
        assert list(client.iter_summaries_columns(["Missing"], at(0), at(600), "30m", TYPES)) == [
            missing
        ]

    def test_resolved_points_are_reused(self, client: PIClient) -> None:
        resolved = client.resolve_points(["Plant.Flow", "Missing"])
        expected = client.summaries_columns(["Plant.Flow", "Missing"], at(0), at(600), "30m", TYPES)
        assert client.summaries_columns(resolved, at(0), at(600), "30m", TYPES) == expected

    @pytest.mark.parametrize(
        ("start", "end", "duration", "window", "basis"),
        [
            (0, 600, "30m", 60, CalculationBasis.TIME_WEIGHTED),
            (0, 600, timedelta(0), 60, CalculationBasis.TIME_WEIGHTED),
            (0, 600, timedelta(minutes=30), 0, CalculationBasis.TIME_WEIGHTED),
            (0, 600, timedelta(minutes=30), -60, CalculationBasis.TIME_WEIGHTED),
            (0, 600, timedelta(minutes=30), 45, CalculationBasis.TIME_WEIGHTED),
            (0, 600, timedelta(minutes=30), 20, CalculationBasis.TIME_WEIGHTED),
            (600, 0, timedelta(minutes=30), 60, CalculationBasis.TIME_WEIGHTED),
            (0, 600, timedelta(minutes=-30), 60, CalculationBasis.TIME_WEIGHTED),
            (0, 600, timedelta(minutes=30), 30, CalculationBasis.EVENT_WEIGHTED),
            (
                600,
                0,
                timedelta(minutes=-30),
                30,
                CalculationBasis.EVENT_WEIGHTED_INCLUDE_BOTH_ENDS,
            ),
        ],
    )
    def test_invalid_window(
        self,
        client: PIClient,
        start: int,
        end: int,
        duration: str | timedelta,
        window: int,
        basis: CalculationBasis,
    ) -> None:
        for tags in ("Plant.Flow", ["Plant.Flow"]):
            with pytest.raises(InvalidArgumentError):
                client.summaries_columns(
                    tags,  # type: ignore[arg-type]
                    at(start),
                    at(end),
                    duration,
                    TYPES,
                    basis,
                    window=timedelta(minutes=window),
                )

    def test_event_weighted_requires_two_intervals_per_window(self, client: PIClient) -> None:
        # 区間が 1 つだけの呼び出しは終端のイベントの扱いが変わる（210 分にイベントがある）ため、
        # 1 区間の窓に分けると分けない結果と一致しない
        count = frozenset({SummaryType.COUNT})
        one = client.summaries_columns(
            "Plant.Flow", at(180), at(210), "30m", count, CalculationBasis.EVENT_WEIGHTED
        )
        two = client.summaries_columns(
            "Plant.Flow", at(180), at(240), "30m", count, CalculationBasis.EVENT_WEIGHTED
        )
        assert one.summaries[SummaryType.COUNT].values.tolist() == [5.0]
        assert two.summaries[SummaryType.COUNT].values.tolist() == [4.0, 7.0]
        for basis in EVENT_WEIGHTED_BASES:
            with pytest.raises(InvalidArgumentError, match="twice"):
                client.summaries_columns(
                    "Plant.Flow",
                    at(0),
                    at(600),
                    timedelta(minutes=30),
                    TYPES,
                    basis,
                    window=timedelta(minutes=30),
                )
        # 時間重み付けは 1 区間の窓でも分けない結果と一致する
        expected = client.summaries_columns("Plant.Flow", at(0), at(600), "30m", TYPES)
        actual = client.summaries_columns(
            "Plant.Flow",
            at(0),
            at(600),
            timedelta(minutes=30),
            TYPES,
            window=timedelta(minutes=30),
        )
        assert actual == expected

    def test_invalid_arguments(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            client.summaries_columns("Plant.Flow", at(0), at(600), "30m", set())
        with pytest.raises(InvalidArgumentError):
            client.summaries_columns(
                ["Plant.Flow"], at(0), at(600), "30m", TYPES, max_concurrency=0
            )
        with pytest.raises(InvalidArgumentError):
            client.summaries_columns(
                "Plant.Flow", datetime(2026, 1, 1), at(600), "30m", TYPES, window=timedelta(hours=1)
            )
        with pytest.raises(PointDataError):
            client.summaries_columns("Plant.Broken", at(0), at(600), "30m", TYPES)


class TestSummaryColumns:
    def test_single_matches_point_summaries(self, client: PIClient) -> None:
        for basis in ALL_BASES:
            expected = client.summary("Plant.Flow", at(0), at(600), TYPES, basis)
            actual = client.summary_columns("Plant.Flow", at(0), at(600), TYPES, basis)
            assert isinstance(actual, PointSummaryColumns)
            assert all(len(columns) == 1 for columns in actual.summaries.values())
            assert_summary_columns_match(actual, expected)

    def test_bulk_matches_point_summaries(self, client: PIClient) -> None:
        tags = ["Missing", "Plant.Broken", "Plant.Valve", "Plant.Flow", "PLANT.FLOW"]
        expected = client.summary(tags, at(600), at(0), TYPES)
        actual = client.summary_columns(tags, at(600), at(0), TYPES)
        assert len(actual) == len(expected) == 5
        for actual_item, expected_item in zip(actual, expected, strict=True):
            if isinstance(expected_item, PointError):
                assert actual_item == expected_item
            else:
                assert isinstance(actual_item, PointSummaryColumns)
                assert_summary_columns_match(actual_item, expected_item)
        assert isinstance(actual[0], PointError) and actual[0].kind is PointErrorKind.NOT_FOUND
        assert isinstance(actual[1], PointError) and actual[1].kind is PointErrorKind.DATA_ERROR

    def test_iter_streams_per_tag(self, client: PIClient) -> None:
        tags = ["Missing", "Plant.Flow", "Plant.Broken", "Plant.Valve"]
        items = list(client.iter_summary_columns(tags, at(0), at(600), TYPES, page_size=1))
        assert [item.point_name for item in items] == [
            "Plant.Flow",
            "Plant.Broken",
            "Plant.Valve",
            "Missing",
        ]
        single = list(client.iter_summary_columns("Plant.Flow", at(0), at(600), TYPES))
        assert single == [items[0]]
        with pytest.raises(InvalidArgumentError):
            client.iter_summary_columns(tags, at(0), at(600), TYPES, operation_timeout=timedelta(0))

    def test_bulk_summary_calls_point_list_summary_once(
        self, client: PIClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[int] = []
        original = PIPointList.Summary

        def spy(self_list: PIPointList, *args: object) -> object:
            calls.append(self_list.Count)
            return original(self_list, *args)  # type: ignore[arg-type]

        monkeypatch.setattr(PIPointList, "Summary", spy)
        tags = ["Plant.Flow", "Plant.Broken", "Plant.Valve", "Missing"]
        results = client.summary(tags, at(0), at(600), TYPES)
        assert calls == [3]
        assert isinstance(results[0], PointSummaries)
        assert results[1] == PointError(
            "Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline"
        )
        columns = client.summary_columns(tags, at(0), at(600), TYPES)
        assert calls == [3, 3]
        assert columns[1] == results[1]


def test_iter_summaries_columns_requests_windows_lazily(
    client: PIClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    original = PIPointList.Summaries

    def spy(self_list: PIPointList, *args: object) -> object:
        calls.append(self_list.Count)
        return original(self_list, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(PIPointList, "Summaries", spy)
    stream: Iterator[object] = client.iter_summaries_columns(
        ["Plant.Flow", "Plant.Valve"],
        at(0),
        at(600),
        timedelta(minutes=30),
        TYPES,
        window=timedelta(hours=2),
    )
    assert calls == []
    first = next(stream)
    assert isinstance(first, PointSummaryColumns)
    assert calls == [2]


def test_iter_summaries_columns_skips_trailing_short_remainder_window_and_empty_chunks(
    client: PIClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 615 分 / 60 分窓・30 分区間（TIME_WEIGHTED）では末尾 15 分端数窓は区間 0 のため要求しない
    single_calls = 0
    orig_single = client._find_one("Plant.Flow").__class__.Summaries  # noqa: SLF001

    def spy_single(self_point: object, *args: object) -> object:
        nonlocal single_calls
        single_calls += 1
        return orig_single(self_point, *args)  # type: ignore[arg-type]

    from OSIsoft.AF.PI import PIPoint

    monkeypatch.setattr(PIPoint, "Summaries", spy_single)
    chunks = list(
        client.iter_summaries_columns(
            "Plant.Flow",
            at(0),
            at(615),
            timedelta(minutes=30),
            TYPES,
            window=timedelta(minutes=60),
        )
    )
    assert single_calls == 10
    assert len(chunks) == 10
    assert all(all(len(col) > 0 for col in chunk.summaries.values()) for chunk in chunks)

    # 全期間が duration 未満（15 分 < 30 分）のとき、window 指定の iter_* は空チャンクを返さず、
    # 結合版 summaries_columns は分割なしと一致する（全種別キー付き・長さ 0）
    assert (
        list(
            client.iter_summaries_columns(
                "Plant.Flow",
                at(0),
                at(15),
                timedelta(minutes=30),
                TYPES,
                window=timedelta(minutes=60),
            )
        )
        == []
    )
    expected_short = client.summaries_columns(
        "Plant.Flow", at(0), at(15), timedelta(minutes=30), TYPES
    )
    actual_short = client.summaries_columns(
        "Plant.Flow", at(0), at(15), timedelta(minutes=30), TYPES, window=timedelta(minutes=60)
    )
    assert actual_short == expected_short
    assert set(actual_short.summaries) == set(TYPES)


def test_bulk_summaries_checks_error_before_point_name(
    client: PIClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from OSIsoft.AF.Asset import AFValue, AFValues
    from OSIsoft.AF.Data import AFSummaryTypes
    from OSIsoft.AF.PI import PIException
    from System.Collections.Generic import Dictionary

    point = client._find_one("Plant.Flow")  # noqa: SLF001

    def fake_bulk_summaries(self_list: PIPointList, *args: object) -> list[object]:
        del self_list, args
        # AFValues.PIPoint は None だが内側の AFValue.PIPoint にタグ名があるエラー結果
        err_val = AFValue(PIException("wrapped inner err"), None, None, AFValueStatus.Bad)
        err_val.PIPoint = point
        err_values = AFValues([err_val])  # PIPoint=None
        d: Dictionary[AFSummaryTypes, AFValues] = Dictionary()
        d.Add(AFSummaryTypes.Average, err_values)
        return [d]

    def fake_bulk_summary(self_list: PIPointList, *args: object) -> list[object]:
        del self_list, args
        # 1 種目目の AFValue.PIPoint は None でエラー、2 種目目にのみ PIPoint があるケース
        err_val = AFValue(PIException("summary inner err"), None, None, AFValueStatus.Bad)
        ok_val = AFValue(1.0, None, None, AFValueStatus.Good)
        ok_val.PIPoint = point
        d: Dictionary[AFSummaryTypes, AFValue] = Dictionary()
        d.Add(AFSummaryTypes.Average, err_val)
        d.Add(AFSummaryTypes.Maximum, ok_val)
        return [d]

    monkeypatch.setattr(PIPointList, "Summaries", fake_bulk_summaries)
    monkeypatch.setattr(PIPointList, "Summary", fake_bulk_summary)

    (res_s,) = client.summaries(["Plant.Flow"], at(0), at(60), "30m", {SummaryType.AVERAGE})
    assert res_s == PointError("Plant.Flow", PointErrorKind.DATA_ERROR, "wrapped inner err")
    (res_sc,) = client.summaries_columns(
        ["Plant.Flow"], at(0), at(60), "30m", {SummaryType.AVERAGE}
    )
    assert res_sc == PointError("Plant.Flow", PointErrorKind.DATA_ERROR, "wrapped inner err")
    (res_1,) = client.summary(
        ["Plant.Flow"], at(0), at(60), {SummaryType.AVERAGE, SummaryType.MAXIMUM}
    )
    assert res_1 == PointError("Plant.Flow", PointErrorKind.DATA_ERROR, "summary inner err")
    (res_1c,) = client.summary_columns(
        ["Plant.Flow"], at(0), at(60), {SummaryType.AVERAGE, SummaryType.MAXIMUM}
    )
    assert res_1c == PointError("Plant.Flow", PointErrorKind.DATA_ERROR, "summary inner err")
