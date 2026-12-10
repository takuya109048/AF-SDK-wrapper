"""PIClient の PlotValues API（plot_values / 列指向 / 遅延ストリーミング）のテスト。"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.PI import PIPointType

from afsdk_wrapper.adapters import InvalidArgumentError, PointDataError, PointNotFoundError
from afsdk_wrapper.adapters.client import PIClient
from afsdk_wrapper.core import (
    COLUMN_FLAG_NUMERIC,
    COLUMN_QUALITY_BAD,
    COLUMN_QUALITY_GOOD,
    DigitalState,
    PageType,
    PointColumns,
    PointError,
    PointErrorKind,
    PointValues,
    Quality,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def ts(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


def _register_plot_server(
    *,
    arc_max_collect: int | None = None,
    bulk_error: str | None = None,
    on_point_read: list[str] | None = None,
) -> PIClient:
    trend = FakePoint(
        "Plant.Trend",
        PIPointType.Float64,
        events=(
            FakeEvent(ts(0), 50.0),
            FakeEvent(ts(5), 40.0),
            FakeEvent(ts(10), 10.0),
            FakeEvent(ts(20), 90.0),
            FakeEvent.system_state(ts(25), "I/O Timeout"),
            FakeEvent.system_state(ts(30), "Shutdown"),
            FakeEvent(ts(40), 60.0),
            FakeEvent(ts(55), 55.0),
        ),
    )
    linear = FakePoint(
        "Plant.Linear",
        PIPointType.Float64,
        events=(
            FakeEvent(ts(0), 1.0),
            FakeEvent(ts(20), 2.0),
            FakeEvent(ts(40), 3.0),
            FakeEvent(ts(60), 4.0),
        ),
    )
    broken = FakePoint("Plant.Broken", error="archive offline")
    register_server(
        "PIDA01",
        (trend, linear, broken),
        default=True,
        arc_max_collect=arc_max_collect,
        bulk_error=bulk_error,
        on_point_read=None if on_point_read is None else on_point_read.append,
    )
    return PIClient.connect("PIDA01")


class TestPlotValues:
    def test_single_plot_values_and_columns_match(self) -> None:
        client = _register_plot_server()

        pv = client.plot_values("plant.trend", ts(0), ts(60), intervals=1)
        assert isinstance(pv, PointValues)
        assert pv.point_name == "Plant.Trend"
        assert [(v.timestamp, v.value, v.quality) for v in pv.values] == [
            (ts(0), 50.0, Quality.GOOD),
            (ts(10), 10.0, Quality.GOOD),
            (ts(20), 90.0, Quality.GOOD),
            (ts(25), DigitalState("I/O Timeout", 246), Quality.BAD),
            (ts(55), 55.0, Quality.GOOD),
        ]

        cols = client.plot_values_columns("Plant.Trend", ts(0), ts(60), intervals=1)
        assert isinstance(cols, PointColumns)
        assert cols.point_name == "Plant.Trend"
        assert len(cols) == 5
        assert cols.values[0] == 50.0
        assert cols.values[1] == 10.0
        assert cols.values[2] == 90.0
        assert math.isnan(cols.values[3])
        assert cols.values[4] == 55.0
        assert cols.qualities.tolist() == [
            COLUMN_QUALITY_GOOD,
            COLUMN_QUALITY_GOOD,
            COLUMN_QUALITY_GOOD,
            COLUMN_QUALITY_BAD,
            COLUMN_QUALITY_GOOD,
        ]
        assert cols.flags.tolist() == [
            COLUMN_FLAG_NUMERIC,
            COLUMN_FLAG_NUMERIC,
            COLUMN_FLAG_NUMERIC,
            0,
            COLUMN_FLAG_NUMERIC,
        ]

        # 降順も一致する
        desc_pv = client.plot_values("Plant.Trend", ts(60), ts(0), intervals=1)
        desc_cols = client.plot_values_columns("Plant.Trend", ts(60), ts(0), intervals=1)
        assert [v.timestamp for v in desc_pv.values] == list(
            reversed([v.timestamp for v in pv.values])
        )
        assert desc_cols.timestamps_us.tolist() == list(reversed(cols.timestamps_us.tolist()))

    def test_bulk_plot_values_preserves_order_and_supports_resolved_points(self) -> None:
        client = _register_plot_server()
        tags = ["Plant.Linear", "Plant.Missing", "Plant.Broken", "plant.trend", "Plant.Linear"]
        resolved = client.resolve_points(tags)

        for target in (tags, resolved):
            pv_results = client.plot_values(target, ts(0), ts(60), intervals=1)
            assert len(pv_results) == 5
            assert isinstance(pv_results[0], PointValues) and [
                v.value for v in pv_results[0].values
            ] == [1.0, 4.0]
            assert pv_results[1] == PointError(
                "Plant.Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Plant.Missing"
            )
            assert pv_results[2] == PointError(
                "Plant.Broken", PointErrorKind.DATA_ERROR, "archive offline"
            )
            assert isinstance(pv_results[3], PointValues) and len(pv_results[3].values) == 5
            assert pv_results[4] == pv_results[0]

            col_results = client.plot_values_columns(target, ts(0), ts(60), intervals=1)
            assert len(col_results) == 5
            assert isinstance(col_results[0], PointColumns)
            assert col_results[0].values.tolist() == [1.0, 4.0]
            assert col_results[1] == pv_results[1]
            assert col_results[2] == pv_results[2]
            assert isinstance(col_results[3], PointColumns) and len(col_results[3]) == 5
            assert col_results[4] == col_results[0]

    def test_iter_plot_values_columns_is_lazy_and_handles_missing_and_overrides(self) -> None:
        reads: list[str] = []
        client = _register_plot_server(on_point_read=reads)

        it = client.iter_plot_values_columns(
            ["Plant.Missing", "Plant.Trend", "Plant.Linear", "Plant.Broken"],
            ts(0),
            ts(60),
            intervals=1,
            page_type=PageType.EVENT_COUNT,
            page_size=10_000,
            operation_timeout=timedelta(seconds=30),
        )
        # イテレータ生成時点ではアーカイブ読み出しが発生しない
        assert reads == []

        first = next(it)
        assert isinstance(first, PointColumns) and first.point_name == "Plant.Trend"
        assert reads == ["Plant.Trend"]

        rest = list(it)
        assert reads == ["Plant.Trend", "Plant.Linear", "Plant.Broken"]
        assert isinstance(rest[0], PointColumns) and rest[0].point_name == "Plant.Linear"
        assert rest[1] == PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive offline")
        assert rest[2] == PointError(
            "Plant.Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Plant.Missing"
        )

        # 単一タグ版も遅延評価される
        reads.clear()
        single_it = client.iter_plot_values_columns("Plant.Linear", ts(0), ts(60), intervals=1)
        assert reads == []
        (single_col,) = list(single_it)
        assert reads == ["Plant.Linear"]
        assert single_col.values.tolist() == [1.0, 4.0]

        # 全件欠損
        all_missing = list(
            client.iter_plot_values_columns(["MissingA", "missinga"], ts(0), ts(60), intervals=1)
        )
        assert all_missing == [
            PointError("MissingA", PointErrorKind.NOT_FOUND, "PI Point not found: MissingA")
        ]

    def test_validation_and_error_translation(self) -> None:
        client = _register_plot_server(arc_max_collect=3)

        for bad_intervals in (0, -5):
            with pytest.raises(InvalidArgumentError, match="intervals"):
                client.plot_values("Plant.Trend", ts(0), ts(60), intervals=bad_intervals)
            with pytest.raises(InvalidArgumentError, match="intervals"):
                client.plot_values_columns(["Plant.Trend"], ts(0), ts(60), intervals=bad_intervals)
            with pytest.raises(InvalidArgumentError, match="intervals"):
                client.iter_plot_values_columns(
                    ["Plant.Trend"], ts(0), ts(60), intervals=bad_intervals
                )

        with pytest.raises(InvalidArgumentError):
            client.plot_values("Plant.Trend", datetime(2026, 1, 1), ts(60), intervals=1)
        with pytest.raises(PointNotFoundError):
            client.plot_values("Plant.Missing", ts(0), ts(60), intervals=1)
        with pytest.raises(PointNotFoundError):
            client.iter_plot_values_columns("Plant.Missing", ts(0), ts(60), intervals=1)
        with pytest.raises(PointDataError, match="archive offline"):
            client.plot_values("Plant.Broken", ts(0), ts(60), intervals=1)
        # ArcMaxCollect (3) を超える 5 点は PointDataError / PointError(DATA_ERROR)
        with pytest.raises(PointDataError, match=r"-11091"):
            client.plot_values_columns("Plant.Trend", ts(0), ts(60), intervals=1)
        # 2 点に縮約される Plant.Linear は ArcMaxCollect (3) 以内で成功
        assert len(client.plot_values_columns("Plant.Linear", ts(0), ts(60), intervals=1)) == 2
        bulk_capped = client.plot_values_columns(
            ["Plant.Trend", "Plant.Linear"], ts(0), ts(60), intervals=1
        )
        assert isinstance(bulk_capped[0], PointError) and "-11091" in bulk_capped[0].message
        assert isinstance(bulk_capped[1], PointColumns) and len(bulk_capped[1]) == 2

    def test_bulk_operation_canceled_extracts_error_for_plot_values(self) -> None:
        client = _register_plot_server(bulk_error="[-10733] Plot bulk timeout")

        with pytest.raises(PointDataError, match=r"\[-10733\] Plot bulk timeout"):
            client.plot_values(["Plant.Trend"], ts(0), ts(60), intervals=1)
        with pytest.raises(PointDataError, match=r"\[-10733\] Plot bulk timeout"):
            client.plot_values_columns(["Plant.Trend"], ts(0), ts(60), intervals=1)
        stream = client.iter_plot_values_columns(["Plant.Trend"], ts(0), ts(60), intervals=1)
        with pytest.raises(PointDataError, match=r"\[-10733\] Plot bulk timeout"):
            next(stream)
