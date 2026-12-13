"""時間窓分割・カーソル境界重複除去・PointColumns スライス/結合の仕様テスト。"""

from __future__ import annotations

import array
import gc
import math
import struct
from datetime import UTC, datetime, timedelta, timezone, tzinfo

import pytest
from fixture_data import load_fixture

from afsdk_wrapper.core import (
    CalculationBasis,
    ChunkCursorStep,
    CursorBoundary,
    DigitalState,
    InvalidArgumentError,
    PointColumns,
    advance_chunk_cursor,
    check_interpolated_window,
    check_summary_window,
    concat_point_columns,
    plan_time_windows,
    point_columns_from_parts,
    reverse_point_columns,
    slice_point_columns,
)

FIXTURE = load_fixture("chunking")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _dt(micros: int) -> datetime:
    return EPOCH + timedelta(microseconds=micros)


def _boundary(raw: list[int] | None) -> CursorBoundary | None:
    return None if raw is None else CursorBoundary(raw[0], raw[1])


def _plan_windows(inp: dict) -> tuple[tuple[datetime, datetime], ...]:
    """`min_last_us` があれば `min_last_window` を渡して窓を計画する。"""
    min_last = inp.get("min_last_us")
    return plan_time_windows(
        _dt(inp["start_us"]),
        _dt(inp["end_us"]),
        timedelta(microseconds=inp["window_us"]),
        min_last_window=None if min_last is None else timedelta(microseconds=min_last),
    )


def _check_interpolated_window(inp: dict) -> None:
    check_interpolated_window(
        _dt(inp["start_us"]),
        _dt(inp["end_us"]),
        timedelta(microseconds=inp["interval_us"]),
        timedelta(microseconds=inp["window_us"]),
    )


def _check_summary_window(inp: dict) -> timedelta | None:
    return check_summary_window(
        _dt(inp["start_us"]),
        _dt(inp["end_us"]),
        timedelta(microseconds=inp["duration_us"]),
        timedelta(microseconds=inp["window_us"]),
        CalculationBasis(inp["basis"]),
    )


class TestCheckInterpolatedWindow:
    @pytest.mark.parametrize(
        "case",
        FIXTURE["interpolated_window_cases"],
        ids=[str(case["name"]) for case in FIXTURE["interpolated_window_cases"]],
    )
    def test_matches_shared_fixture(self, case: dict) -> None:
        _check_interpolated_window(case["input"])

    @pytest.mark.parametrize(
        "case",
        FIXTURE["interpolated_window_error_cases"],
        ids=[str(case["name"]) for case in FIXTURE["interpolated_window_error_cases"]],
    )
    def test_errors_match_shared_fixture(self, case: dict) -> None:
        with pytest.raises(InvalidArgumentError):
            _check_interpolated_window(case["input"])

    def test_rejects_naive_civil_out_of_range_and_wrong_types(self) -> None:
        hour = timedelta(hours=1)
        past_max = datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=timezone(timedelta(hours=-23)))
        with pytest.raises(InvalidArgumentError):
            check_interpolated_window(datetime(2024, 1, 1), _dt(0), hour, hour)
        with pytest.raises(InvalidArgumentError):
            check_interpolated_window(_dt(0), past_max, hour, hour)
        check_interpolated_window(_dt(0), _dt(10), timedelta.max, timedelta.max)
        with pytest.raises(InvalidArgumentError):
            check_interpolated_window(_dt(0), _dt(10), timedelta.min, timedelta.max)
        with pytest.raises(TypeError):
            check_interpolated_window(
                _dt(0),
                _dt(0),
                "1h",  # type: ignore[arg-type]
                hour,
            )


class TestCheckSummaryWindow:
    @pytest.mark.parametrize(
        "case",
        FIXTURE["summary_window_cases"],
        ids=[str(case["name"]) for case in FIXTURE["summary_window_cases"]],
    )
    def test_matches_shared_fixture(self, case: dict) -> None:
        expected = case["expected_min_last_us"]
        assert _check_summary_window(case["input"]) == (
            None if expected is None else timedelta(microseconds=expected)
        )

    @pytest.mark.parametrize(
        "case",
        FIXTURE["summary_window_error_cases"],
        ids=[str(case["name"]) for case in FIXTURE["summary_window_error_cases"]],
    )
    def test_errors_match_shared_fixture(self, case: dict) -> None:
        with pytest.raises(InvalidArgumentError):
            _check_summary_window(case["input"])

    def test_rejects_naive_and_wrong_types(self) -> None:
        hour = timedelta(hours=1)
        with pytest.raises(InvalidArgumentError):
            check_summary_window(
                datetime(2024, 1, 1), _dt(0), hour, hour, CalculationBasis.TIME_WEIGHTED
            )
        with pytest.raises(TypeError):
            check_summary_window(
                _dt(0),
                _dt(0),
                "1h",  # type: ignore[arg-type]
                hour,
                CalculationBasis.TIME_WEIGHTED,
            )
        with pytest.raises(TypeError):
            check_summary_window(
                _dt(0),
                _dt(0),
                hour,
                hour,
                "time_weighted",  # type: ignore[arg-type]
            )

    def test_min_last_window_plans_with_plan_time_windows(self) -> None:
        start = datetime(2024, 1, 1, tzinfo=UTC)
        end = start + timedelta(hours=5)
        duration = timedelta(hours=1)
        window = timedelta(hours=2)
        min_last = check_summary_window(
            start, end, duration, window, CalculationBasis.EVENT_WEIGHTED
        )
        assert min_last == timedelta(hours=2)
        windows = plan_time_windows(start, end, window, min_last_window=min_last)
        assert windows == (
            (start, start + timedelta(hours=2)),
            (start + timedelta(hours=2), end),
        )


class TestPlanTimeWindows:
    @pytest.mark.parametrize(
        "case",
        FIXTURE["window_cases"],
        ids=[str(case["name"]) for case in FIXTURE["window_cases"]],
    )
    def test_matches_shared_fixture(self, case: dict) -> None:
        windows = _plan_windows(case["input"])
        expected = tuple((_dt(a), _dt(b)) for a, b in case["expected"])
        assert windows == expected
        # 隣接窓の境界 datetime オブジェクトが共有される
        for i in range(len(windows) - 1):
            assert windows[i][1] is windows[i + 1][0]

    @pytest.mark.parametrize(
        "case",
        FIXTURE["window_error_cases"],
        ids=[str(case["name"]) for case in FIXTURE["window_error_cases"]],
    )
    def test_errors_match_shared_fixture(self, case: dict) -> None:
        with pytest.raises(InvalidArgumentError):
            _plan_windows(case["input"])

    def test_min_last_window_must_be_timedelta(self) -> None:
        with pytest.raises(TypeError):
            plan_time_windows(
                _dt(0),
                _dt(10),
                timedelta(microseconds=5),
                min_last_window=5,  # type: ignore[arg-type]
            )

    def test_non_utc_offset_is_normalized_to_utc(self) -> None:
        jst = timezone(timedelta(hours=9))
        start = datetime(2026, 1, 1, 9, 0, tzinfo=jst)
        end = datetime(2026, 1, 1, 11, 30, tzinfo=jst)
        windows = plan_time_windows(start, end, timedelta(hours=1))
        assert windows == (
            (datetime(2026, 1, 1, 0, 0, tzinfo=UTC), datetime(2026, 1, 1, 1, 0, tzinfo=UTC)),
            (datetime(2026, 1, 1, 1, 0, tzinfo=UTC), datetime(2026, 1, 1, 2, 0, tzinfo=UTC)),
            (datetime(2026, 1, 1, 2, 0, tzinfo=UTC), datetime(2026, 1, 1, 2, 30, tzinfo=UTC)),
        )
        assert all(a.tzinfo is UTC and b.tzinfo is UTC for a, b in windows)

    def test_accepts_datetime_and_timedelta_subclasses(self) -> None:
        class SubDateTime(datetime):
            pass

        class SubTimeDelta(timedelta):
            pass

        start = SubDateTime(2026, 1, 1, 0, 0, tzinfo=UTC)
        end = SubDateTime(2026, 1, 1, 2, 30, tzinfo=UTC)
        windows = plan_time_windows(start, end, SubTimeDelta(hours=1))
        assert windows == (
            (datetime(2026, 1, 1, 0, 0, tzinfo=UTC), datetime(2026, 1, 1, 1, 0, tzinfo=UTC)),
            (datetime(2026, 1, 1, 1, 0, tzinfo=UTC), datetime(2026, 1, 1, 2, 0, tzinfo=UTC)),
            (datetime(2026, 1, 1, 2, 0, tzinfo=UTC), datetime(2026, 1, 1, 2, 30, tzinfo=UTC)),
        )
        assert all(type(a) is datetime and type(b) is datetime for a, b in windows)

    def test_rejects_naive_and_wrong_types(self) -> None:
        t0 = datetime(2026, 1, 1, tzinfo=UTC)
        with pytest.raises(InvalidArgumentError):
            plan_time_windows(datetime(2026, 1, 1), t0, timedelta(hours=1))
        with pytest.raises(InvalidArgumentError):
            plan_time_windows(t0, datetime(2026, 1, 2), timedelta(hours=1))
        with pytest.raises(TypeError):
            plan_time_windows("2026-01-01", t0, timedelta(hours=1))  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            plan_time_windows(t0, t0, 60)  # type: ignore[arg-type]

    def test_naive_tzinfo_civil_range_and_timedelta_extremes(self) -> None:
        class _NaiveTzInfo(tzinfo):
            def utcoffset(self, dt: datetime | None) -> timedelta | None:
                return None

            def dst(self, dt: datetime | None) -> timedelta | None:
                return None

            def tzname(self, dt: datetime | None) -> str | None:
                return None

        t0 = datetime(2026, 1, 1, tzinfo=UTC)
        t1 = datetime(2026, 1, 2, tzinfo=UTC)
        naive_tz = datetime(2026, 1, 1, tzinfo=_NaiveTzInfo())
        past_max = datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=timezone(timedelta(hours=-23)))
        before_min = datetime(1, 1, 1, 0, 0, 0, tzinfo=timezone(timedelta(hours=23)))

        with pytest.raises(InvalidArgumentError):
            plan_time_windows(naive_tz, t1, timedelta(hours=1))
        with pytest.raises(InvalidArgumentError):
            check_summary_window(
                naive_tz, t1, timedelta(hours=1), timedelta(hours=1), CalculationBasis.TIME_WEIGHTED
            )
        with pytest.raises(InvalidArgumentError):
            plan_time_windows(t0, past_max, timedelta(hours=1))
        with pytest.raises(InvalidArgumentError):
            plan_time_windows(before_min, t0, timedelta(hours=1))
        with pytest.raises(InvalidArgumentError):
            check_summary_window(
                t0, past_max, timedelta(hours=1), timedelta(hours=1), CalculationBasis.TIME_WEIGHTED
            )
        with pytest.raises(InvalidArgumentError):
            check_summary_window(
                before_min,
                t0,
                timedelta(hours=1),
                timedelta(hours=1),
                CalculationBasis.TIME_WEIGHTED,
            )

        # timedelta.max / min は i64 あふれの OverflowError にせず仕様どおり処理する
        assert plan_time_windows(t0, t1, timedelta.max) == ((t0, t1),)
        assert plan_time_windows(t0, t1, timedelta(hours=1), min_last_window=timedelta.max) == (
            (t0, t1),
        )
        with pytest.raises(InvalidArgumentError):
            plan_time_windows(t0, t1, timedelta.min)
        with pytest.raises(InvalidArgumentError):
            plan_time_windows(t0, t1, timedelta(hours=1), min_last_window=timedelta.min)
        assert (
            check_summary_window(
                t0, t1, timedelta.max, timedelta.max, CalculationBasis.TIME_WEIGHTED
            )
            is None
        )
        assert check_summary_window(
            t0,
            t1,
            timedelta(days=200_000_000),
            timedelta(days=400_000_000),
            CalculationBasis.EVENT_WEIGHTED,
        ) == timedelta(days=400_000_000)
        with pytest.raises(InvalidArgumentError):
            check_summary_window(
                t0, t1, timedelta.max, timedelta.max, CalculationBasis.EVENT_WEIGHTED
            )
        with pytest.raises(InvalidArgumentError):
            check_summary_window(
                t0, t1, timedelta.min, timedelta.max, CalculationBasis.TIME_WEIGHTED
            )


class TestAdvanceChunkCursor:
    @pytest.mark.parametrize(
        "case",
        FIXTURE["cursor_cases"],
        ids=[str(case["name"]) for case in FIXTURE["cursor_cases"]],
    )
    def test_matches_shared_fixture_list_and_buffer(self, case: dict) -> None:
        inp = case["input"]
        exp = case["expected"]
        expected = ChunkCursorStep(
            exp["skip_count"],
            _boundary(exp["next_boundary"]),
            exp["has_more"],
        )
        # list[int] 経路
        actual_list = advance_chunk_cursor(
            inp["timestamps_us"],
            _boundary(inp["previous"]),
            descending=inp["descending"],
            max_count=inp["max_count"],
        )
        assert actual_list == expected

        # PointColumns.timestamps_us（ゼロコピー memoryview 経路）
        cols = point_columns_from_parts(
            "A",
            [ts / 1_000_000.0 for ts in inp["timestamps_us"]],
            [1.0] * len(inp["timestamps_us"]),
            [192] * len(inp["timestamps_us"]),
        )
        actual_mv = advance_chunk_cursor(
            cols.timestamps_us,
            _boundary(inp["previous"]),
            descending=inp["descending"],
            max_count=inp["max_count"],
        )
        assert actual_mv == expected

        # array.array('q') 経路
        arr = array.array("q", inp["timestamps_us"])
        actual_arr = advance_chunk_cursor(
            arr,
            _boundary(inp["previous"]),
            descending=inp["descending"],
            max_count=inp["max_count"],
        )
        assert actual_arr == expected

    @pytest.mark.parametrize(
        "case",
        FIXTURE["cursor_error_cases"],
        ids=[str(case["name"]) for case in FIXTURE["cursor_error_cases"]],
    )
    def test_errors_match_shared_fixture(self, case: dict) -> None:
        inp = case["input"]
        with pytest.raises(InvalidArgumentError):
            advance_chunk_cursor(
                inp["timestamps_us"],
                _boundary(inp["previous"]),
                descending=inp["descending"],
                max_count=inp["max_count"],
            )

    def test_unaligned_buffer_and_tuple_and_error_types(self) -> None:
        # 1 バイトずらした非アライン int64 memoryview でも正しく読める
        raw = b"\xff" + struct.pack("<3q", 10, 20, 20)
        unaligned = memoryview(raw)[1:].cast("q")
        step = advance_chunk_cursor(unaligned, max_count=3)
        assert step == ChunkCursorStep(0, CursorBoundary(20, 2), True)

        # tuple 経路
        assert advance_chunk_cursor((10, 20), max_count=3) == ChunkCursorStep(
            0, CursorBoundary(20, 1), False
        )

        # 非連続 memoryview は BufferError
        cols = point_columns_from_parts("A", [0.0, 1.0, 2.0, 3.0], [1.0] * 4, [192] * 4)
        with pytest.raises(BufferError):
            advance_chunk_cursor(cols.timestamps_us[::2])

        # float64 memoryview は TypeError
        with pytest.raises(TypeError, match="int64"):
            advance_chunk_cursor(cols.values)

        # 2D memoryview は TypeError
        two_d = memoryview(struct.pack("<4q", 1, 2, 3, 4)).cast("q", shape=(2, 2))
        with pytest.raises(TypeError, match="1-dimensional"):
            advance_chunk_cursor(two_d)

        # 負の max_count は InvalidArgumentError
        with pytest.raises(InvalidArgumentError, match="max_count"):
            advance_chunk_cursor([10], max_count=-5)

        # bytes / bytearray / int32 array は 1 バイトずつ誤解釈せず TypeError
        packed = struct.pack("<2q", 10, 20)
        with pytest.raises(TypeError, match="int64"):
            advance_chunk_cursor(packed)
        with pytest.raises(TypeError, match="int64"):
            advance_chunk_cursor(bytearray(packed))
        with pytest.raises(TypeError, match="int64"):
            advance_chunk_cursor(array.array("i", [10, 20]))

    def test_cursor_count_overflow_raises_invalid_argument(self) -> None:
        import ctypes

        max_usize = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1
        boundary = CursorBoundary(10, max_usize)
        with pytest.raises(InvalidArgumentError, match="overflow"):
            advance_chunk_cursor([20, 10], boundary)

    def test_cursor_types_dataclass_contract(self) -> None:
        b = CursorBoundary(100, 2)
        assert b == CursorBoundary(timestamp_us=100, count_at_timestamp=2)
        assert hash(b) == hash(CursorBoundary(100, 2))
        assert repr(b) == "CursorBoundary(timestamp_us=100, count_at_timestamp=2)"
        match b:
            case CursorBoundary(ts, cnt):
                assert (ts, cnt) == (100, 2)
        with pytest.raises(InvalidArgumentError):
            CursorBoundary(100, 0)
        with pytest.raises(InvalidArgumentError):
            CursorBoundary(100, -1)

        step = ChunkCursorStep(2, b, True)
        assert repr(step) == (
            "ChunkCursorStep(skip_count=2, "
            "next_boundary=CursorBoundary(timestamp_us=100, count_at_timestamp=2), has_more=True)"
        )
        assert repr(ChunkCursorStep(0, None, False)) == (
            "ChunkCursorStep(skip_count=0, next_boundary=None, has_more=False)"
        )
        match step:
            case ChunkCursorStep(skip, nxt, more):
                assert (skip, nxt, more) == (2, b, True)
        with pytest.raises(InvalidArgumentError):
            ChunkCursorStep(-1, None, False)


class TestSliceAndConcatPointColumns:
    def test_slice_point_columns_and_zero_copy_identity(self) -> None:
        cols = point_columns_from_parts(
            "Plant.Flow",
            [0.0, 1.0, 2.0, 3.0],
            [10.0, None, 30.0, 40.0],
            [192, 0, 64 | 24, 192 | 32768],
        )
        # 全範囲は同一オブジェクトをゼロコピー返却
        assert slice_point_columns(cols, 0) is cols
        assert slice_point_columns(cols, 0, 4) is cols

        mid = slice_point_columns(cols, 1, 3)
        assert mid.point_name == "Plant.Flow"
        assert mid.timestamps_us.tolist() == [1_000_000, 2_000_000]
        assert math.isnan(mid.values[0]) and mid.values[1] == 30.0
        assert mid.qualities.tolist() == [0, 1]
        assert mid.flags.tolist() == [0, 5]

        tail = slice_point_columns(cols, 2)
        assert tail.timestamps_us.tolist() == [2_000_000, 3_000_000]

        empty = slice_point_columns(cols, 2, 2)
        assert len(empty) == 0 and empty.point_name == "Plant.Flow"

        # 範囲外・負数・逆転は InvalidArgumentError
        for args in [(-1, 2), (0, -1), (3, 2), (0, 5), (5, None)]:
            with pytest.raises(InvalidArgumentError):
                slice_point_columns(cols, args[0], args[1])

    def test_concat_point_columns_and_lifetime_safety(self) -> None:
        c1 = point_columns_from_parts(
            "Plant.Flow", [0.0, 1.0], [10.0, DigitalState("No Data", 248)], [192, 0]
        )
        c_empty = point_columns_from_parts("Plant.Flow", [], [], [])
        c2 = point_columns_from_parts("Plant.Flow", [2.0], [30.0], [192 | 24])

        # 1 チャンクのみはゼロコピー返却
        assert concat_point_columns([c1]) is c1

        # ジェネレーター入力・空チャンク混在
        combined = concat_point_columns(chunk for chunk in (c1, c_empty, c2))
        assert combined.point_name == "Plant.Flow"
        assert len(combined) == 3
        assert combined.timestamps_us.tolist() == [0, 1_000_000, 2_000_000]
        assert combined.values[0] == 10.0
        assert math.isnan(combined.values[1])
        assert combined.values[2] == 30.0
        assert combined.qualities.tolist() == [2, 0, 2]
        assert combined.flags.tolist() == [4, 0, 5]

        # 元チャンクを解放しても結合結果の memoryview は安全に生存
        ts_mv = combined.timestamps_us
        del c1, c_empty, c2, combined
        gc.collect()
        assert ts_mv.tolist() == [0, 1_000_000, 2_000_000]

    def test_concat_point_columns_errors(self) -> None:
        a = point_columns_from_parts("A", [0.0], [1.0], [192])
        b = point_columns_from_parts("B", [1.0], [2.0], [192])
        with pytest.raises(InvalidArgumentError, match="empty"):
            concat_point_columns([])
        with pytest.raises(InvalidArgumentError, match="point_name mismatch"):
            concat_point_columns([a, b])
        with pytest.raises(TypeError, match="PointColumns"):
            concat_point_columns([a, "not-columns"])  # type: ignore[list-item]

    def test_reverse_point_columns_and_zero_copy_identity(self) -> None:
        empty = point_columns_from_parts("Plant.Flow", [], [], [])
        single = point_columns_from_parts("Plant.Flow", [1.0], [10.0], [192])
        assert reverse_point_columns(empty) is empty
        assert reverse_point_columns(single) is single

        cols = point_columns_from_parts(
            "Plant.Flow",
            [0.0, 1.0, 2.0],
            [10.0, DigitalState("No Data", 248), 30.0],
            [192, 0, 64 | 24 | 32768],
        )
        rev = reverse_point_columns(cols)
        assert rev.point_name == "Plant.Flow"
        assert rev.timestamps_us.tolist() == [2_000_000, 1_000_000, 0]
        assert rev.values[0] == 30.0
        assert math.isnan(rev.values[1])
        assert rev.values[2] == 10.0
        assert rev.qualities.tolist() == [1, 0, 2]
        assert rev.flags.tolist() == [7, 0, 4]
        assert reverse_point_columns(rev) == cols

        ts_mv = rev.timestamps_us
        del cols, rev
        gc.collect()
        assert ts_mv.tolist() == [2_000_000, 1_000_000, 0]

    def test_end_to_end_chunked_retrieval_dedup_and_concat(self) -> None:
        # 昇順・重複タイムスタンプを含む全イベントを max_count=3 でチャンク取得し結合する模擬
        all_events = [
            (0.0, 1.0, 192),
            (1.0, 2.0, 192),
            (1.0, 3.0, 192),
            (2.0, 4.0, 192),
            (2.0, 5.0, 192),
            (3.0, 6.0, 192),
            (4.0, 7.0, 192),
        ]
        expected = point_columns_from_parts(
            "Plant.Flow",
            [e[0] for e in all_events],
            [e[1] for e in all_events],
            [e[2] for e in all_events],
        )

        # 窓 [0, 2], [2, 4] × 窓内 max_count=3 の二重分割で重複・欠落ゼロを確認
        windows = plan_time_windows(_dt(0), _dt(4_000_000), timedelta(seconds=2))
        emitted: list[PointColumns] = []
        boundary: CursorBoundary | None = None
        for win_start, win_end in windows:
            cursor_sec = (win_start - EPOCH).total_seconds()
            end_sec = (win_end - EPOCH).total_seconds()
            while True:
                page = [e for e in all_events if cursor_sec <= e[0] <= end_sec][:3]
                chunk = point_columns_from_parts(
                    "Plant.Flow",
                    [e[0] for e in page],
                    [e[1] for e in page],
                    [e[2] for e in page],
                )
                step = advance_chunk_cursor(chunk.timestamps_us, boundary, max_count=3)
                trimmed = slice_point_columns(chunk, step.skip_count)
                if len(trimmed) > 0:
                    emitted.append(trimmed)
                boundary = step.next_boundary
                if not step.has_more:
                    break
                assert boundary is not None
                cursor_sec = boundary.timestamp_us / 1_000_000.0

        assert concat_point_columns(emitted) == expected
