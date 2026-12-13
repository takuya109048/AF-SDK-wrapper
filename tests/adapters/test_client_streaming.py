"""Step 2 adapters 機能の仕様テスト:
- PIPagingConfiguration 柔軟化・呼び出しごとの生成・OperationCanceledException 時の Error 抽出
- 事前解決ハンドル ResolvedPoints（FindPIPoints / PIPointList 再利用）
- 遅延ストリーミング API（iter_recorded_values_columns / iter_interpolated_values_columns）
- ArcMaxCollect 回避の時間窓分割・chunk_max_count カーソルページング・Rust チャンク結合
"""

from __future__ import annotations

import array
import math
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta, timezone
from typing import cast

import pytest
from afsdk_fake import set_environment
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFValues, AFValueStatus
from OSIsoft.AF.PI import (
    PIException,
    PIPageType,
    PIPagingConfiguration,
    PIPoint,
    PIPointList,
    PIPointType,
)
from System import (
    AggregateException,
    ArgumentException,
    FormatException,
    OperationCanceledException,
    TimeSpan,
)
from System import Exception as NetException

from afsdk_wrapper.adapters import InvalidArgumentError, PointDataError, PointNotFoundError
from afsdk_wrapper.adapters import bridge as bridge_module
from afsdk_wrapper.adapters.client import PIClient, ResolvedPoints
from afsdk_wrapper.adapters.net_errors import translate_errors
from afsdk_wrapper.core import (
    BoundaryType,
    PageType,
    PointColumns,
    PointError,
    PointErrorKind,
    SummaryType,
    concat_point_columns,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)
JST = timezone(timedelta(hours=9))


def ts(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


def assert_columns_equal(actual: PointColumns, expected: PointColumns) -> None:
    """NaN の位置も含めて PointColumns の全列が完全一致することを検証する。"""
    assert actual.point_name == expected.point_name
    assert len(actual) == len(expected)
    assert actual.timestamps_us.tolist() == expected.timestamps_us.tolist()
    assert actual.qualities.tolist() == expected.qualities.tolist()
    assert actual.flags.tolist() == expected.flags.tolist()
    for a_val, e_val in zip(actual.values.tolist(), expected.values.tolist(), strict=True):
        if math.isnan(e_val):
            assert math.isnan(a_val)
        else:
            assert a_val == e_val


def _dense_events() -> tuple[FakeEvent, ...]:
    """境界重複・同一時刻複数イベント・Bad/Substituted/Annotated 混在のイベント列（21 件）。"""
    return (
        FakeEvent(ts(0), 1.0),
        FakeEvent(ts(10), 2.0),
        FakeEvent(ts(20), 3.0),
        # 窓境界 (30m) に同一時刻 3 件
        FakeEvent(ts(30), 4.0),
        FakeEvent(ts(30), 4.5, AFValueStatus.Good | AFValueStatus.Substituted),
        FakeEvent.system_state(ts(30), "I/O Timeout"),
        FakeEvent(ts(40), 5.0),
        FakeEvent(ts(45), 6.0, AFValueStatus.Questionable | AFValueStatus.Annotated),
        # カーソル途中 (50m) に同一時刻 2 件
        FakeEvent(ts(50), 7.0),
        FakeEvent(ts(50), 7.5),
        FakeEvent(ts(55), 8.0),
        # 窓境界 (60m) に同一時刻 2 件
        FakeEvent(ts(60), 9.0),
        FakeEvent(ts(60), 9.5),
        FakeEvent(ts(70), 10.0),
        FakeEvent(ts(80), 11.0),
        FakeEvent(ts(85), 12.0),
        # 窓境界 (90m) に 1 件
        FakeEvent(ts(90), 13.0),
        FakeEvent(ts(95), 14.0),
        FakeEvent(ts(100), 15.0),
        FakeEvent(ts(110), 16.0),
        # 終端 (120m) に 1 件
        FakeEvent(ts(120), 17.0),
    )


class TestPagingConfigurationAndErrors:
    def test_connect_configures_paging_and_creates_fresh_config_per_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))
        register_server("PIDA01", (flow,), default=True)
        timeout = timedelta(seconds=90)
        client = PIClient.connect(
            "PIDA01",
            page_size=50_000,
            page_type=PageType.EVENT_COUNT,
            operation_timeout=timeout,
        )
        assert client.page_size == 50_000
        assert client.page_type is PageType.EVENT_COUNT
        assert client.operation_timeout == timeout

        captured: list[PIPagingConfiguration] = []
        original = PIPointList.RecordedValues

        def spy_recorded(
            self_list: PIPointList,
            time_range: object,
            boundary: object,
            filter_expr: str | None,
            include_filtered: bool,
            paging: PIPagingConfiguration | None,
            max_count: int = 0,
        ) -> object:
            assert paging is not None
            captured.append(paging)
            return original(
                self_list,
                time_range,  # type: ignore[arg-type]
                boundary,  # type: ignore[arg-type]
                filter_expr,
                include_filtered,
                paging,
                max_count,
            )

        monkeypatch.setattr(PIPointList, "RecordedValues", spy_recorded)

        client.recorded_values(["Plant.Flow"], ts(0), ts(10))
        client.recorded_values_columns(["Plant.Flow"], ts(0), ts(10))
        list(
            client.iter_recorded_values_columns(
                ["Plant.Flow"],
                ts(0),
                ts(10),
                page_type=PageType.TAG_COUNT,
                page_size=250,
                operation_timeout=timedelta(seconds=30),
            )
        )

        assert len(captured) == 3
        # 呼び出しごとに別インスタンスが生成される
        assert captured[0] is not captured[1]
        assert captured[1] is not captured[2]
        assert captured[0].PageType is PIPageType.EventCount
        assert captured[0].PageSize == 50_000
        assert captured[0].OperationTimeoutOverride == TimeSpan.FromSeconds(90)
        assert captured[1].PageType is PIPageType.EventCount
        # iter_* の呼び出し単位上書きが効き、クライアント既定値は変わらない
        assert captured[2].PageType is PIPageType.TagCount
        assert captured[2].PageSize == 250
        assert captured[2].OperationTimeoutOverride == TimeSpan.FromSeconds(30)
        assert client.page_type is PageType.EVENT_COUNT
        assert client.page_size == 50_000

    def test_invalid_paging_args_rejected_eagerly(self) -> None:
        register_server("PIDA01", (), default=True)
        with pytest.raises(InvalidArgumentError):
            PIClient.connect("PIDA01", page_size=0)
        with pytest.raises(InvalidArgumentError):
            PIClient.connect("PIDA01", operation_timeout=timedelta(0))
        with pytest.raises(InvalidArgumentError):
            PIClient.connect("PIDA01", operation_timeout=timedelta(seconds=-5))
        with pytest.raises(InvalidArgumentError):
            PIClient.connect("PIDA01", operation_timeout=timedelta.max)
        with pytest.raises((InvalidArgumentError, TypeError)):
            PIClient.connect("PIDA01", page_type="event_count")  # type: ignore[arg-type]

        client = PIClient.connect("PIDA01")
        with pytest.raises(InvalidArgumentError):
            client.iter_recorded_values_columns(["Plant.Flow"], ts(0), ts(10), page_size=0)
        with pytest.raises(InvalidArgumentError):
            client.iter_recorded_values_columns(
                ["Plant.Flow"], ts(0), ts(10), operation_timeout=timedelta(seconds=-1)
            )

    def test_bulk_operation_canceled_extracts_pi_exception(self) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))
        register_server(
            "PIDA01",
            (flow,),
            default=True,
            bulk_error="[-10733] Bulk RPC timed out",
        )
        client = PIClient.connect("PIDA01")

        with pytest.raises(PointDataError, match=r"\[-10733\] Bulk RPC timed out"):
            client.recorded_values(["Plant.Flow"], ts(0), ts(10))
        with pytest.raises(PointDataError, match=r"\[-10733\] Bulk RPC timed out"):
            client.recorded_values_columns(["Plant.Flow"], ts(0), ts(10))
        with pytest.raises(PointDataError, match=r"\[-10733\] Bulk RPC timed out"):
            client.interpolated_values(["Plant.Flow"], ts(0), ts(10), timedelta(minutes=5))
        with pytest.raises(PointDataError, match=r"\[-10733\] Bulk RPC timed out"):
            client.summaries(
                ["Plant.Flow"], ts(0), ts(10), timedelta(minutes=5), {SummaryType.AVERAGE}
            )
        # 遅延ストリーミングでも反復開始時に paging.Error を抽出する
        stream = client.iter_recorded_values_columns(["Plant.Flow"], ts(0), ts(10))
        with pytest.raises(PointDataError, match=r"\[-10733\] Bulk RPC timed out"):
            next(stream)

    def test_bulk_operation_canceled_extracts_aggregate_exceptions(self) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))

        # 複数 PIException を包んだ AggregateException
        register_server(
            "PIDA_AGG",
            (flow,),
            bulk_error=AggregateException([PIException("err-A"), PIException("err-B")]),
        )
        with pytest.raises(PointDataError, match="err-A; err-B"):
            PIClient.connect("PIDA_AGG").recorded_values_columns(["Plant.Flow"], ts(0), ts(10))

        # 入れ子の AggregateException
        nested = AggregateException([AggregateException([PIException("deep-err")])])
        register_server("PIDA_NESTED", (flow,), bulk_error=nested)
        with pytest.raises(PointDataError, match="deep-err"):
            list(
                PIClient.connect("PIDA_NESTED").iter_interpolated_values_columns(
                    ["Plant.Flow"], ts(0), ts(10), timedelta(minutes=5)
                )
            )

        # 全件が引数系例外なら InvalidArgumentError
        arg_agg = AggregateException([ArgumentException("bad-a"), FormatException("bad-f")])
        register_server("PIDA_ARG", (flow,), bulk_error=arg_agg)
        with pytest.raises(InvalidArgumentError, match="bad-a; bad-f"):
            PIClient.connect("PIDA_ARG").recorded_values(["Plant.Flow"], ts(0), ts(10))

        # 引数系と PIException の混在は PointDataError
        mixed_agg = AggregateException([ArgumentException("bad-a"), PIException("pi-b")])
        register_server("PIDA_MIX", (flow,), bulk_error=mixed_agg)
        with pytest.raises(PointDataError, match="bad-a; pi-b"):
            PIClient.connect("PIDA_MIX").recorded_values(["Plant.Flow"], ts(0), ts(10))

    def test_translate_errors_operation_canceled_edge_cases(self) -> None:
        # Error が None の OperationCanceledException
        config = PIPagingConfiguration(PIPageType.TagCount, 10)
        with (
            pytest.raises(PointDataError, match="canceled without error"),
            translate_errors(config),
        ):
            raise OperationCanceledException("canceled without error")

        # 空の AggregateException
        config._set_error(AggregateException("empty-agg", ()))
        with pytest.raises(PointDataError, match="empty-agg"), translate_errors(config):
            raise OperationCanceledException("outer")

        # 一般の System.Exception（PIException 以外）
        config._set_error(NetException("generic timeout"))
        with pytest.raises(PointDataError, match="generic timeout"), translate_errors(config):
            raise OperationCanceledException("outer")


class TestResolvedPoints:
    def test_resolve_points_properties_and_reuse_skips_find_pi_points(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        flow = FakePoint(
            "Plant.Flow",
            PIPointType.Float64,
            events=(FakeEvent(ts(0), 10.0), FakeEvent(ts(30), 20.0), FakeEvent(ts(60), 30.0)),
        )
        valve = FakePoint(
            "Plant.Valve", PIPointType.Int32, step=True, events=(FakeEvent(ts(0), 1),)
        )
        broken = FakePoint("Plant.Broken", error="offline")
        register_server("PIDA01", (flow, valve, broken), default=True)
        register_server("PIDA02", (flow,))
        client = PIClient.connect("PIDA01")
        other_client = PIClient.connect("PIDA02")

        find_calls = 0
        original_find = PIPoint.FindPIPoints

        def counting_find(*args: object, **kwargs: object) -> object:
            nonlocal find_calls
            find_calls += 1
            return original_find(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(PIPoint, "FindPIPoints", staticmethod(counting_find))

        # 事前解決は 1 回だけ FindPIPoints を呼ぶ
        resolved = client.resolve_points(
            ["plant.flow", "Missing", "PLANT.FLOW", "Plant.Broken", "missing", "Plant.Valve"]
        )
        assert isinstance(resolved, ResolvedPoints)
        assert find_calls == 1
        assert resolved.server_name == "PIDA01"
        assert resolved.requested_tags == (
            "plant.flow",
            "Missing",
            "PLANT.FLOW",
            "Plant.Broken",
            "missing",
            "Plant.Valve",
        )
        assert resolved.found_tags == ("Plant.Flow", "Plant.Broken", "Plant.Valve")
        assert resolved.missing_tags == ("Missing",)
        assert "PIDA01" in repr(resolved)

        # 各種メソッドへ繰り返し渡しても FindPIPoints は再実行されない
        cur = client.current_value(resolved)
        assert len(cur) == 6
        assert cur[0] == cur[2]
        assert isinstance(cur[1], PointError) and cur[1].kind is PointErrorKind.NOT_FOUND
        assert isinstance(cur[4], PointError) and cur[4].point_name == "missing"

        rec = client.recorded_values(resolved, ts(0), ts(60))
        cols = client.recorded_values_columns(resolved, ts(0), ts(60), window=timedelta(minutes=30))
        interp = client.interpolated_values_columns(
            resolved, ts(0), ts(60), timedelta(minutes=30), window=timedelta(minutes=30)
        )
        sums = client.summary(resolved, ts(0), ts(60), {SummaryType.AVERAGE})
        streamed = list(
            client.iter_recorded_values_columns(
                resolved, ts(0), ts(60), window=timedelta(minutes=30), chunk_max_count=2
            )
        )
        assert len(rec) == len(cols) == len(interp) == len(sums) == 6
        assert streamed
        assert find_calls == 1

        # 空シーケンスは FindPIPoints を呼ばない
        empty = client.resolve_points([])
        assert empty.requested_tags == ()
        assert empty.found_tags == ()
        assert empty.missing_tags == ()
        assert find_calls == 1

        # str 単体は拒否
        with pytest.raises(InvalidArgumentError, match="sequence of tag names"):
            client.resolve_points("Plant.Flow")  # type: ignore[arg-type]

        # 別サーバーの ResolvedPoints は拒否
        with pytest.raises(InvalidArgumentError, match="belongs to server"):
            other_client.recorded_values_columns(resolved, ts(0), ts(60))
        with pytest.raises(InvalidArgumentError, match="belongs to server"):
            other_client.iter_recorded_values_columns(resolved, ts(0), ts(60))


class TestLazyStreaming:
    def test_iter_recorded_and_interpolated_are_truly_lazy(self) -> None:
        reads: list[str] = []
        points = tuple(
            FakePoint(
                f"Tag.{i}",
                PIPointType.Float64,
                events=(FakeEvent(ts(0), float(i)), FakeEvent(ts(30), float(i + 10))),
            )
            for i in range(4)
        )
        register_server("PIDA01", points, default=True, on_point_read=reads.append)
        client = PIClient.connect("PIDA01")

        # 一括ストリーミング: イテレータ生成時点では 0 件しか読まない
        it = client.iter_recorded_values_columns(
            ["Tag.0", "Tag.1", "Tag.2", "Missing"], ts(0), ts(30)
        )
        assert reads == []

        first = next(it)
        assert isinstance(first, PointColumns) and first.point_name == "Tag.0"
        assert reads == ["Tag.0"]

        second = next(it)
        assert isinstance(second, PointColumns) and second.point_name == "Tag.1"
        assert reads == ["Tag.0", "Tag.1"]
        # ここで打ち切れば Tag.2 は一度もアーカイブから読まれない

        # 時間窓分割でも遅延評価される
        reads.clear()
        win_it = client.iter_recorded_values_columns(
            ["Tag.0", "Tag.1"], ts(0), ts(60), window=timedelta(minutes=30)
        )
        assert reads == []
        chunk = next(win_it)
        assert isinstance(chunk, PointColumns) and chunk.point_name == "Tag.0"
        assert reads == ["Tag.0"]

        # 単一タグ内挿ストリーミングも遅延評価される
        reads.clear()
        single_it = client.iter_interpolated_values_columns(
            "Tag.3", ts(0), ts(30), timedelta(minutes=15)
        )
        assert reads == []
        single_col = next(single_it)
        assert isinstance(single_col, PointColumns) and len(single_col) == 3
        assert reads == ["Tag.3"]

    def test_iter_validates_arguments_eagerly_before_iteration(self) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))
        register_server("PIDA01", (flow,), default=True)
        client = PIClient.connect("PIDA01")

        with pytest.raises(PointNotFoundError):
            client.iter_recorded_values_columns("Missing", ts(0), ts(10))
        with pytest.raises(InvalidArgumentError):
            client.iter_recorded_values_columns("Plant.Flow", datetime(2026, 1, 1), ts(10))
        with pytest.raises(InvalidArgumentError):
            client.iter_recorded_values_columns("Plant.Flow", ts(0), ts(10), window=timedelta(0))
        with pytest.raises(InvalidArgumentError):
            client.iter_recorded_values_columns("Plant.Flow", ts(0), ts(10), chunk_max_count=0)
        with pytest.raises(InvalidArgumentError, match="BoundaryType.INSIDE"):
            client.iter_recorded_values_columns(
                "Plant.Flow",
                ts(0),
                ts(10),
                boundary=BoundaryType.OUTSIDE,
                window=timedelta(minutes=5),
            )
        with pytest.raises(InvalidArgumentError, match="BoundaryType.INSIDE"):
            client.iter_recorded_values_columns(
                "Plant.Flow",
                ts(0),
                ts(10),
                boundary=BoundaryType.INTERPOLATED,
                chunk_max_count=5,
            )
        with pytest.raises(InvalidArgumentError):
            client.iter_interpolated_values_columns("Plant.Flow", ts(0), ts(10), timedelta(0))
        with pytest.raises(InvalidArgumentError, match="timedelta"):
            client.iter_interpolated_values_columns(
                "Plant.Flow", ts(0), ts(10), "5m", window=timedelta(minutes=10)
            )
        with pytest.raises(InvalidArgumentError, match="exact multiple"):
            client.iter_interpolated_values_columns(
                "Plant.Flow", ts(0), ts(10), timedelta(minutes=3), window=timedelta(minutes=5)
            )
        with pytest.raises(InvalidArgumentError, match="start <= end"):
            client.iter_interpolated_values_columns(
                "Plant.Flow", ts(10), ts(0), timedelta(minutes=5), window=timedelta(minutes=5)
            )
        with pytest.raises(InvalidArgumentError, match="start >= end"):
            client.iter_interpolated_values_columns(
                "Plant.Flow", ts(0), ts(10), timedelta(minutes=-5), window=timedelta(minutes=5)
            )

    def test_missing_tags_emitted_once_even_across_multiple_windows(self) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))
        register_server("PIDA01", (flow,), default=True)
        client = PIClient.connect("PIDA01")

        # 全件欠損
        all_missing = list(client.iter_recorded_values_columns(["M1", "m1", "M2"], ts(0), ts(60)))
        assert all_missing == [
            PointError("M1", PointErrorKind.NOT_FOUND, "PI Point not found: M1"),
            PointError("M2", PointErrorKind.NOT_FOUND, "PI Point not found: M2"),
        ]

        # 4 窓でも欠損タグは末尾に 1 回ずつ
        items = list(
            client.iter_recorded_values_columns(
                ["Plant.Flow", "M1", "m1"],
                ts(0),
                ts(120),
                window=timedelta(minutes=30),
            )
        )
        errors = [item for item in items if isinstance(item, PointError)]
        assert errors == [PointError("M1", PointErrorKind.NOT_FOUND, "PI Point not found: M1")]

    def test_plain_streaming_yields_columns_data_errors_and_missing_at_end(self) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 10.0),))
        broken = FakePoint("Plant.Broken", error="offline")
        register_server("PIDA01", (flow, broken), default=True)
        client = PIClient.connect("PIDA01")

        rec_items = list(
            client.iter_recorded_values_columns(
                ["Plant.Missing", "Plant.Broken", "Plant.Flow"], ts(0), ts(10)
            )
        )
        assert len(rec_items) == 3
        assert rec_items[0] == PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "offline")
        assert isinstance(rec_items[1], PointColumns) and rec_items[1].point_name == "Plant.Flow"
        assert rec_items[2] == PointError(
            "Plant.Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Plant.Missing"
        )

        interp_items = list(
            client.iter_interpolated_values_columns(
                ["Plant.Missing", "Plant.Broken", "Plant.Flow"],
                ts(0),
                ts(10),
                "5m",
            )
        )
        assert len(interp_items) == 3
        assert interp_items[0] == PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "offline")
        assert isinstance(interp_items[1], PointColumns) and len(interp_items[1]) == 3
        assert interp_items[2] == PointError(
            "Plant.Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Plant.Missing"
        )

    def test_iter_columns_uses_bridge_extractor_when_loaded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class FakePacked:
            TimestampsUsBytes: bytes
            ValuesBytes: bytes
            QualitiesBytes: bytes
            FlagsBytes: bytes

        flow = FakePoint(
            "Plant.Flow",
            PIPointType.Float64,
            events=(FakeEvent(ts(0), 10.0), FakeEvent(ts(10), 20.0)),
        )
        register_server("PIDA01", (flow,), default=True)
        client = PIClient.connect("PIDA01")

        calls = 0

        def fake_bridge(values: AFValues) -> FakePacked:
            nonlocal calls
            calls += 1
            ts_arr = array.array(
                "q", [int(round(v.Timestamp.UtcSeconds * 1_000_000)) for v in values]
            )
            val_arr = array.array("d", [float(v.Value) for v in values])
            q_arr = bytearray([2] * len(ts_arr))
            f_arr = bytearray([4] * len(ts_arr))
            return FakePacked(ts_arr.tobytes(), val_arr.tobytes(), bytes(q_arr), bytes(f_arr))

        monkeypatch.setattr(bridge_module, "_extractor", fake_bridge)
        chunks = list(client.iter_recorded_values_columns("Plant.Flow", ts(0), ts(10)))
        assert calls == 1
        assert len(chunks) == 1
        assert chunks[0].values.tolist() == [10.0, 20.0]


class TestArcMaxCollectChunking:
    def _register_oracle_and_limited(
        self, *, arc_max_collect: int = 5
    ) -> tuple[PIClient, PIClient]:
        dense = FakePoint("Plant.Dense", PIPointType.Float64, events=_dense_events())
        sparse = FakePoint(
            "Plant.Sparse",
            PIPointType.Float64,
            events=(FakeEvent(ts(15), 100.0), FakeEvent(ts(75), 200.0)),
        )
        empty = FakePoint("Plant.Empty", PIPointType.Float64, events=())
        broken = FakePoint("Plant.Broken", error="archive offline")
        register_server("ORACLE", (dense, sparse, empty, broken))
        register_server(
            "LIMITED",
            (dense, sparse, empty, broken),
            arc_max_collect=arc_max_collect,
        )
        return PIClient.connect("ORACLE"), PIClient.connect("LIMITED")

    def test_single_recorded_avoids_arc_max_collect_ascending_and_descending(self) -> None:
        oracle, limited = self._register_oracle_and_limited(arc_max_collect=5)

        # 分割なしでは ArcMaxCollect [-11091] で失敗する
        with pytest.raises(PointDataError, match=r"-11091"):
            limited.recorded_values_columns("Plant.Dense", ts(0), ts(120))

        expected_asc = oracle.recorded_values_columns("Plant.Dense", ts(0), ts(120))
        expected_desc = oracle.recorded_values_columns("Plant.Dense", ts(120), ts(0))
        assert len(expected_asc) == 21
        assert len(expected_desc) == 21

        # 1. chunk_max_count のみ（昇順・降順）
        asc_cursor = limited.recorded_values_columns(
            "Plant.Dense", ts(0), ts(120), chunk_max_count=5
        )
        desc_cursor = limited.recorded_values_columns(
            "Plant.Dense", ts(120), ts(0), chunk_max_count=5
        )
        assert_columns_equal(asc_cursor, expected_asc)
        assert_columns_equal(desc_cursor, expected_desc)

        # 1b. 降順の最終終端 (ts(30)) に同一時刻 3 件クラスターが乗るケース
        #     (cursor_start == w_end で RecordedValuesByCount(forward=False) が降順を保持)
        expected_desc_to_30 = oracle.recorded_values_columns("Plant.Dense", ts(120), ts(30))
        actual_desc_to_30 = limited.recorded_values_columns(
            "Plant.Dense", ts(120), ts(30), chunk_max_count=4
        )
        assert_columns_equal(actual_desc_to_30, expected_desc_to_30)

        # 2. window + chunk_max_count の 2 次元分割（昇順・降順・別タイムゾーン入力）
        asc_2d = limited.recorded_values_columns(
            "Plant.Dense",
            ts(0).astimezone(JST),
            ts(120).astimezone(JST),
            window=timedelta(minutes=30),
            chunk_max_count=4,
        )
        desc_2d = limited.recorded_values_columns(
            "Plant.Dense",
            ts(120),
            ts(0),
            window=timedelta(minutes=30),
            chunk_max_count=4,
        )
        assert_columns_equal(asc_2d, expected_asc)
        assert_columns_equal(desc_2d, expected_desc)

        # 3. iter_recorded_values_columns の各チャンクを concat しても完全一致、かつ空チャンクなし
        chunks = list(
            limited.iter_recorded_values_columns(
                "Plant.Dense", ts(0), ts(120), window=timedelta(minutes=30), chunk_max_count=5
            )
        )
        assert len(chunks) > 1
        assert all(len(c) > 0 for c in chunks)
        assert_columns_equal(concat_point_columns(chunks), expected_asc)

        # 4. PI 時刻文字列・フィルター式との組み合わせ
        with set_environment(now=ts(120)):
            expected_filtered = oracle.recorded_values_columns(
                "Plant.Dense", "*-2h", "*", filter_expression="'Plant.Dense' >= 5"
            )
            actual_filtered = limited.recorded_values_columns(
                "Plant.Dense",
                "*-2h",
                "*",
                window=timedelta(minutes=30),
                chunk_max_count=4,
                filter_expression="'Plant.Dense' >= 5",
            )
            assert_columns_equal(actual_filtered, expected_filtered)

        # 5. ゼロ幅・空タグ
        at_30 = limited.recorded_values_columns(
            "Plant.Dense", ts(30), ts(30), window=timedelta(minutes=10), chunk_max_count=5
        )
        assert len(at_30) == 3
        assert (
            list(
                limited.iter_recorded_values_columns(
                    "Plant.Empty", ts(0), ts(120), window=timedelta(minutes=30)
                )
            )
            == []
        )
        empty_col = limited.recorded_values_columns(
            "plant.empty", ts(0), ts(120), window=timedelta(minutes=30)
        )
        assert empty_col.point_name == "Plant.Empty" and len(empty_col) == 0

    def test_bulk_recorded_avoids_arc_max_collect_with_mixed_tags(self) -> None:
        oracle, limited = self._register_oracle_and_limited(arc_max_collect=5)
        tags = [
            "Plant.Sparse",
            "Plant.Missing",
            "Plant.Dense",
            "Plant.Empty",
            "Plant.Broken",
            "plant.dense",
        ]

        # 分割なしでは Plant.Dense が [-11091] で PointError になる
        raw = limited.recorded_values_columns(tags, ts(0), ts(120))
        assert isinstance(raw[2], PointError) and "-11091" in raw[2].message

        expected = oracle.recorded_values_columns(tags, ts(0), ts(120))

        # chunk_max_count のみ + ResolvedPoints（昇順）
        resolved = limited.resolve_points(tags)
        actual = limited.recorded_values_columns(resolved, ts(0), ts(120), chunk_max_count=5)
        assert len(actual) == len(expected) == 6
        for act, exp in zip(actual, expected, strict=True):
            if isinstance(exp, PointError):
                assert act == exp
            else:
                assert isinstance(act, PointColumns)
                assert_columns_equal(act, exp)

        # window + chunk_max_count（降順・窓境界に 3 件同一時刻クラスターあり）
        expected_desc = oracle.recorded_values_columns(tags, ts(120), ts(0))
        actual_desc = limited.recorded_values_columns(
            resolved, ts(120), ts(0), window=timedelta(minutes=45), chunk_max_count=4
        )
        for act, exp in zip(actual_desc, expected_desc, strict=True):
            if isinstance(exp, PointError):
                assert act == exp
            else:
                assert isinstance(act, PointColumns)
                assert_columns_equal(act, exp)

        # 一括降順の最終終端 (ts(30)) に 3 件同一時刻クラスターが乗るケース
        expected_bulk_30 = oracle.recorded_values_columns(tags, ts(120), ts(30))
        actual_bulk_30 = limited.recorded_values_columns(
            resolved, ts(120), ts(30), chunk_max_count=4
        )
        for act, exp in zip(actual_bulk_30, expected_bulk_30, strict=True):
            if isinstance(exp, PointError):
                assert act == exp
            else:
                assert isinstance(act, PointColumns)
                assert_columns_equal(act, exp)

    def test_cursor_stall_raises_invalid_argument_single_and_bulk(self) -> None:
        # 同一時刻 3 件で chunk_max_count=3 → 進行不可を即時検出
        burst = FakePoint(
            "Plant.Burst",
            PIPointType.Float64,
            events=(
                FakeEvent(ts(0), 1.0),
                FakeEvent(ts(0), 2.0),
                FakeEvent(ts(0), 3.0),
                FakeEvent(ts(10), 4.0),
            ),
        )
        single = FakePoint("Plant.Single", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))
        register_server("PIDA01", (burst, single), default=True)
        client = PIClient.connect("PIDA01")

        with pytest.raises(InvalidArgumentError):
            list(
                client.iter_recorded_values_columns("Plant.Burst", ts(0), ts(10), chunk_max_count=3)
            )
        with pytest.raises(InvalidArgumentError):
            list(
                client.iter_recorded_values_columns(
                    ["Plant.Burst"], ts(0), ts(10), chunk_max_count=3
                )
            )
        # chunk_max_count=1 は 1 イベントだけでも前進できないため即時検出される
        with pytest.raises(InvalidArgumentError):
            list(
                client.iter_recorded_values_columns(
                    "Plant.Single", ts(0), ts(10), chunk_max_count=1
                )
            )

    def test_bulk_continuation_error_yields_point_error_and_prevents_partial_collect(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dense = FakePoint("Plant.Dense", PIPointType.Float64, events=_dense_events())
        sparse = FakePoint("Plant.Sparse", PIPointType.Float64, events=(FakeEvent(ts(10), 1.0),))
        register_server("PIDA01", (dense, sparse), default=True)
        client = PIClient.connect("PIDA01")

        # バルクの初回 1 ページ目は成功させ、単一ポイント継続取得の 2 回目で PIException を送出する
        original_point_recorded = PIPoint.RecordedValues
        dense_calls = 0

        def fail_on_second(
            self_point: PIPoint,
            time_range: object,
            boundary: object,
            filter_expr: str | None,
            include_filtered: bool,
            max_count: int = 0,
        ) -> AFValues:
            nonlocal dense_calls
            if self_point.Name == "Plant.Dense":
                dense_calls += 1
                if dense_calls == 2:
                    raise PIException("archive disconnected mid-cursor")
            return original_point_recorded(
                self_point,
                time_range,  # type: ignore[arg-type]
                boundary,  # type: ignore[arg-type]
                filter_expr,
                include_filtered,
                max_count,
            )

        monkeypatch.setattr(PIPoint, "RecordedValues", fail_on_second)

        # iter_* では 1 チャンク目の後に DATA_ERROR が返り、他タグは正常に返る
        items = list(
            client.iter_recorded_values_columns(
                ["Plant.Dense", "Plant.Sparse"], ts(0), ts(120), chunk_max_count=5
            )
        )
        assert any(isinstance(i, PointColumns) and i.point_name == "Plant.Sparse" for i in items)
        assert any(
            isinstance(i, PointError)
            and i.point_name == "Plant.Dense"
            and i.kind is PointErrorKind.DATA_ERROR
            and "archive disconnected mid-cursor" in i.message
            for i in items
        )

        # recorded_values_columns（結合版）は欠けた部分データを成功扱いせず PointError を返す
        dense_calls = 0
        collected = client.recorded_values_columns(
            ["Plant.Dense", "Plant.Sparse"], ts(0), ts(120), chunk_max_count=5
        )
        assert isinstance(collected[0], PointError)
        assert collected[0].kind is PointErrorKind.DATA_ERROR
        assert "archive disconnected mid-cursor" in collected[0].message
        assert isinstance(collected[1], PointColumns) and len(collected[1]) == 1

    def test_recorded_values_columns_rejects_conflicting_max_count(self) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))
        register_server("PIDA01", (flow,), default=True)
        client = PIClient.connect("PIDA01")

        with pytest.raises(InvalidArgumentError, match="cannot be combined"):
            client.recorded_values_columns(
                "Plant.Flow", ts(0), ts(10), max_count=5, window=timedelta(minutes=5)
            )
        with pytest.raises(InvalidArgumentError, match="cannot be combined"):
            client.recorded_values_columns(
                "Plant.Flow", ts(0), ts(10), max_count=5, chunk_max_count=5
            )
        with pytest.raises(InvalidArgumentError, match="non-negative"):
            client.recorded_values_columns(
                "Plant.Flow", ts(0), ts(10), max_count=-1, window=timedelta(minutes=5)
            )

    def test_interpolated_window_chunking_avoids_arc_max_collect(self) -> None:
        oracle, limited = self._register_oracle_and_limited(arc_max_collect=5)

        # 分割なしでは 11 点 > arc_max_collect(5) で失敗
        with pytest.raises(PointDataError, match=r"-11091"):
            limited.interpolated_values_columns(
                "Plant.Dense", ts(0), ts(100), timedelta(minutes=10)
            )

        # 昇順・正の間隔・端数窓あり（100m を 30m 窓 × 10m 間隔で分割 → 30m, 30m, 30m, 10m）
        expected_asc = oracle.interpolated_values_columns(
            "Plant.Dense", ts(0), ts(100), timedelta(minutes=10)
        )
        actual_asc = limited.interpolated_values_columns(
            "Plant.Dense",
            ts(0),
            ts(100),
            timedelta(minutes=10),
            window=timedelta(minutes=30),
        )
        assert_columns_equal(actual_asc, expected_asc)

        # 降順・負の間隔・端数窓あり
        expected_desc = oracle.interpolated_values_columns(
            "Plant.Dense", ts(100), ts(0), timedelta(minutes=-10)
        )
        actual_desc = limited.interpolated_values_columns(
            "Plant.Dense",
            ts(100),
            ts(0),
            timedelta(minutes=-10),
            window=timedelta(minutes=30),
        )
        assert_columns_equal(actual_desc, expected_desc)

        # ゼロ幅
        zero_col = limited.interpolated_values_columns(
            "Plant.Dense", ts(0), ts(0), timedelta(minutes=10), window=timedelta(minutes=30)
        )
        assert len(zero_col) == 1

        # 一括取得（正常・欠損・エラー混在）
        tags = ["Plant.Dense", "Plant.Missing", "Plant.Broken", "Plant.Sparse"]
        expected_bulk = oracle.interpolated_values_columns(
            tags, ts(0), ts(100), timedelta(minutes=10)
        )
        actual_bulk = limited.interpolated_values_columns(
            limited.resolve_points(tags),
            ts(0),
            ts(100),
            timedelta(minutes=10),
            window=timedelta(minutes=30),
        )
        for act, exp in zip(actual_bulk, expected_bulk, strict=True):
            if isinstance(exp, PointError):
                assert act == exp
            else:
                assert isinstance(act, PointColumns)
                assert_columns_equal(act, exp)

        # iter_interpolated_values_columns のチャンク出力も空なしで完全一致
        chunks = list(
            limited.iter_interpolated_values_columns(
                "Plant.Dense",
                ts(0),
                ts(100),
                timedelta(minutes=10),
                window=timedelta(minutes=30),
            )
        )
        assert len(chunks) == 4
        assert all(len(c) > 0 for c in chunks)
        assert_columns_equal(concat_point_columns(chunks), expected_asc)

        # 型チェッカ向けに Iterable の整合も確認
        items: Iterable[PointColumns] = cast(Iterable[PointColumns], chunks)
        assert sum(len(c) for c in items) == len(expected_asc)


class TestStreamingAuditFixes:
    def test_include_filtered_rejected_with_window_or_chunk_max_count(self) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))
        register_server("PIDA01", (flow,), default=True)
        client = PIClient.connect("PIDA01")

        for tags in ("Plant.Flow", ["Plant.Flow"]):
            with pytest.raises(InvalidArgumentError, match="include_filtered"):
                client.recorded_values_columns(
                    tags,  # type: ignore[arg-type]
                    ts(0),
                    ts(60),
                    window=timedelta(minutes=30),
                    include_filtered=True,
                )
            with pytest.raises(InvalidArgumentError, match="include_filtered"):
                client.iter_recorded_values_columns(
                    tags,  # type: ignore[arg-type]
                    ts(0),
                    ts(60),
                    window=timedelta(minutes=30),
                    include_filtered=True,
                )
            with pytest.raises(InvalidArgumentError, match="include_filtered"):
                client.recorded_values_columns(
                    tags,  # type: ignore[arg-type]
                    ts(0),
                    ts(60),
                    chunk_max_count=5,
                    include_filtered=True,
                )
            with pytest.raises(InvalidArgumentError, match="include_filtered"):
                client.iter_recorded_values_columns(
                    tags,  # type: ignore[arg-type]
                    ts(0),
                    ts(60),
                    chunk_max_count=5,
                    include_filtered=True,
                )
            with pytest.raises(InvalidArgumentError, match="include_filtered"):
                client.interpolated_values_columns(
                    tags,  # type: ignore[arg-type]
                    ts(0),
                    ts(60),
                    timedelta(minutes=10),
                    window=timedelta(minutes=30),
                    include_filtered=True,
                )
            with pytest.raises(InvalidArgumentError, match="include_filtered"):
                client.iter_interpolated_values_columns(
                    tags,  # type: ignore[arg-type]
                    ts(0),
                    ts(60),
                    timedelta(minutes=10),
                    window=timedelta(minutes=30),
                    include_filtered=True,
                )

    def test_non_windowed_bulk_iter_does_not_call_afsdk_until_first_next(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        flow = FakePoint(
            "Plant.Flow",
            PIPointType.Float64,
            events=(FakeEvent(ts(0), 1.0), FakeEvent(ts(60), 2.0)),
        )
        register_server("PIDA01", (flow,), default=True)
        client = PIClient.connect("PIDA01")

        calls: list[str] = []
        orig_rec = PIPointList.RecordedValues
        orig_int = PIPointList.InterpolatedValues
        orig_plot = PIPointList.PlotValues

        def spy_rec(self_list: PIPointList, *args: object) -> object:
            calls.append("recorded")
            return orig_rec(self_list, *args)  # type: ignore[arg-type]

        def spy_int(self_list: PIPointList, *args: object) -> object:
            calls.append("interpolated")
            return orig_int(self_list, *args)  # type: ignore[arg-type]

        def spy_plot(self_list: PIPointList, *args: object) -> object:
            calls.append("plot")
            return orig_plot(self_list, *args)  # type: ignore[arg-type]

        monkeypatch.setattr(PIPointList, "RecordedValues", spy_rec)
        monkeypatch.setattr(PIPointList, "InterpolatedValues", spy_int)
        monkeypatch.setattr(PIPointList, "PlotValues", spy_plot)

        it_rec = client.iter_recorded_values_columns(["Plant.Flow"], ts(0), ts(60))
        it_int = client.iter_interpolated_values_columns(
            ["Plant.Flow"], ts(0), ts(60), timedelta(minutes=30)
        )
        it_plot = client.iter_plot_values_columns(["Plant.Flow"], ts(0), ts(60), 2)
        assert calls == []

        assert isinstance(next(it_rec), PointColumns)
        assert calls == ["recorded"]
        assert isinstance(next(it_int), PointColumns)
        assert calls == ["recorded", "interpolated"]
        assert isinstance(next(it_plot), PointColumns)
        assert calls == ["recorded", "interpolated", "plot"]

    def test_descending_end_page_uses_recorded_values_not_by_count(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # ts(30) より過去に大量のイベントがあっても、降順終端ページは RecordedValuesByCount で
        # 過去をスキャンせず RecordedValues(AFTimeRange(ts(30), ts(30))) + reverse で処理する
        past_events = tuple(
            FakeEvent(ts(0) - timedelta(minutes=i + 1), float(i)) for i in range(50)
        )
        dense = FakePoint("Plant.Dense", PIPointType.Float64, events=past_events + _dense_events())
        register_server("PIDA01", (dense,), default=True)
        client = PIClient.connect("PIDA01")

        expected = client.recorded_values_columns("Plant.Dense", ts(120), ts(30))

        def forbid_by_count(*args: object, **kwargs: object) -> object:
            raise AssertionError("RecordedValuesByCount must not be called for descending end page")

        monkeypatch.setattr(PIPoint, "RecordedValuesByCount", forbid_by_count)
        actual = client.recorded_values_columns("Plant.Dense", ts(120), ts(30), chunk_max_count=4)
        assert_columns_equal(actual, expected)

    def test_interpolated_window_validates_multiple_before_window_count(self) -> None:
        flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(ts(0), 1.0),))
        register_server("PIDA01", (flow,), default=True)
        client = PIClient.connect("PIDA01")

        # 100 万窓を超える期間でも非整数倍の検証が先に行われる
        far_end = BASE + timedelta(days=365 * 5)
        with pytest.raises(InvalidArgumentError, match="exact multiple"):
            client.interpolated_values_columns(
                "Plant.Flow",
                BASE,
                far_end,
                timedelta(seconds=3),
                window=timedelta(seconds=5),
            )

    def test_multi_window_bulk_deduplicates_data_errors_and_drops_broken_tags(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        flow = FakePoint(
            "Plant.Flow",
            PIPointType.Float64,
            events=(FakeEvent(ts(10), 1.0), FakeEvent(ts(50), 2.0), FakeEvent(ts(80), 3.0)),
        )
        broken = FakePoint("Plant.Broken", error="archive offline")
        register_server("PIDA01", (flow, broken), default=True)
        client = PIClient.connect("PIDA01")

        queried_counts: list[int] = []
        orig_rec = PIPointList.RecordedValues

        def spy_rec(self_list: PIPointList, *args: object) -> object:
            queried_counts.append(self_list.Count)
            return orig_rec(self_list, *args)  # type: ignore[arg-type]

        monkeypatch.setattr(PIPointList, "RecordedValues", spy_rec)
        items = list(
            client.iter_recorded_values_columns(
                ["Plant.Broken", "Plant.Flow", "Missing"],
                ts(0),
                ts(90),
                window=timedelta(minutes=30),
            )
        )
        data_errors = [
            item
            for item in items
            if isinstance(item, PointError) and item.kind is PointErrorKind.DATA_ERROR
        ]
        assert data_errors == [
            PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive offline")
        ]
        # 1 窓目は 2 タグ、2 窓目以降は壊れたタグを除いた 1 タグのみを問い合わせる
        assert queried_counts == [2, 1, 1]

    def test_collect_bulk_and_boundaries_match_tag_names_case_insensitively(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        flow = FakePoint(
            "Plant.Flow",
            PIPointType.Float64,
            events=(FakeEvent(ts(0), 1.0), FakeEvent(ts(30), 2.0), FakeEvent(ts(60), 3.0)),
        )
        register_server("PIDA01", (flow,), default=True)
        client = PIClient.connect("PIDA01")
        expected = client.recorded_values_columns(["Plant.Flow"], ts(0), ts(60))

        from afsdk_wrapper.adapters import convert as convert_mod

        orig_convert = convert_mod.to_point_columns

        # 1. found_tags ("Plant.Flow") と大文字小文字が異なる名前 ("plant.flow") でも
        #    _collect_bulk が結合できる
        monkeypatch.setattr(
            convert_mod,
            "to_point_columns",
            lambda name, values: orig_convert(name.lower(), values),
        )
        actual = client.recorded_values_columns(
            ["Plant.Flow"], ts(0), ts(60), window=timedelta(minutes=30)
        )
        assert isinstance(actual[0], PointColumns)
        assert isinstance(expected[0], PointColumns)
        assert actual[0].timestamps_us.tolist() == expected[0].timestamps_us.tolist()
        assert actual[0].values.tolist() == expected[0].values.tolist()

        # 2. 窓ごとに大文字小文字が揺れても boundaries 辞書が重複境界（ts(30)）を正しく除去する
        toggle = 0

        def mixed_case_cols(point_name: str, values: AFValues) -> PointColumns:
            nonlocal toggle
            toggle += 1
            alt = point_name.lower() if toggle % 2 == 1 else point_name.upper()
            return orig_convert(alt, values)

        monkeypatch.setattr(convert_mod, "to_point_columns", mixed_case_cols)
        chunks = list(
            client.iter_recorded_values_columns(
                ["Plant.Flow"], ts(0), ts(60), window=timedelta(minutes=30)
            )
        )
        all_ts = [
            t for c in chunks if isinstance(c, PointColumns) for t in c.timestamps_us.tolist()
        ]
        assert all_ts == expected[0].timestamps_us.tolist()

    def test_piclient_connect_translates_net_errors(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from afsdk_wrapper.adapters import client as client_mod

        class _FailingPIServers:
            @property
            def DefaultPIServer(self) -> object:
                raise PIException("directory lookup failed")

            def __getitem__(self, name: str) -> object:
                del name
                raise PIException("directory lookup failed")

        monkeypatch.setattr(client_mod, "PIServers", _FailingPIServers)
        with pytest.raises(PointDataError, match="directory lookup failed"):
            PIClient.connect()
        with pytest.raises(PointDataError, match="directory lookup failed"):
            PIClient.connect("PIDA01")
