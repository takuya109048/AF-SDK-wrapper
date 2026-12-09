"""PIClient の列指向取得 API（recorded_values_columns / interpolated_values_columns）のテスト。"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.PI import PIPointType

from afsdk_wrapper.adapters import PointDataError, PointNotFoundError
from afsdk_wrapper.adapters.client import PIClient
from afsdk_wrapper.core import (
    COLUMN_FLAG_NUMERIC,
    COLUMN_QUALITY_BAD,
    COLUMN_QUALITY_GOOD,
    PointColumns,
    PointError,
    PointErrorKind,
    Quality,
)


def _setup_client() -> tuple[PIClient, datetime]:
    day = datetime(2025, 12, 31, tzinfo=UTC)
    flow = FakePoint(
        "Plant.Flow",
        PIPointType.Float64,
        events=(
            FakeEvent(day, 10.0),
            FakeEvent(day + timedelta(hours=6), 20.0),
            FakeEvent.system_state(day + timedelta(hours=12), "I/O Timeout"),
            FakeEvent(day + timedelta(hours=18), 30.0),
        ),
    )
    valve = FakePoint(
        "Plant.Valve",
        PIPointType.Int32,
        step=True,
        events=(
            FakeEvent(day, 0),
            FakeEvent(day + timedelta(hours=12), 1),
        ),
    )
    broken = FakePoint("Plant.Broken", error="archive is offline")
    register_server("PIDA01", (flow, valve, broken), default=True)
    return PIClient.connect("PIDA01"), day


def test_recorded_values_columns_matches_recorded_values() -> None:
    client, day = _setup_client()
    end = day + timedelta(days=1)

    pv = client.recorded_values("Plant.Flow", day, end)
    cols = client.recorded_values_columns("Plant.Flow", day, end)

    assert isinstance(cols, PointColumns)
    assert cols.point_name == pv.point_name
    assert len(cols) == len(pv.values) == 4
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    expected_us = [int((v.timestamp - epoch) // timedelta(microseconds=1)) for v in pv.values]
    assert cols.timestamps_us.tolist() == expected_us
    assert cols.values[0] == 10.0
    assert cols.values[1] == 20.0
    assert math.isnan(cols.values[2])
    assert cols.values[3] == 30.0
    assert cols.qualities.tolist() == [
        COLUMN_QUALITY_GOOD,
        COLUMN_QUALITY_GOOD,
        COLUMN_QUALITY_BAD,
        COLUMN_QUALITY_GOOD,
    ]
    assert cols.flags.tolist() == [
        COLUMN_FLAG_NUMERIC,
        COLUMN_FLAG_NUMERIC,
        0,
        COLUMN_FLAG_NUMERIC,
    ]
    # フィルター式と include_filtered も同じように効く
    filtered = client.recorded_values_columns(
        "Plant.Flow",
        day,
        end,
        filter_expression="'Plant.Flow' >= 20",
        include_filtered=True,
    )
    assert len(filtered) == 4
    assert filtered.qualities[0] == COLUMN_QUALITY_BAD
    assert filtered.flags[0] == 0
    assert filtered.values[1] == 20.0


def test_recorded_values_columns_bulk_and_errors() -> None:
    client, day = _setup_client()
    end = day + timedelta(days=1)

    with pytest.raises(PointNotFoundError):
        client.recorded_values_columns("Plant.Missing", day, end)
    with pytest.raises(PointDataError):
        client.recorded_values_columns("Plant.Broken", day, end)

    results = client.recorded_values_columns(
        ["plant.valve", "Plant.Broken", "Plant.Missing", "Plant.Flow"],
        day,
        end,
    )
    assert isinstance(results[0], PointColumns)
    assert results[0].point_name == "Plant.Valve"
    assert results[0].values.tolist() == [0.0, 1.0]
    assert results[1] == PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline")
    assert results[2] == PointError(
        "Plant.Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Plant.Missing"
    )
    assert isinstance(results[3], PointColumns)
    assert len(results[3]) == 4


def test_interpolated_values_columns_single_and_bulk() -> None:
    client, day = _setup_client()
    end = day + timedelta(hours=12)

    pv = client.interpolated_values("Plant.Valve", day, end, "6h")
    cols = client.interpolated_values_columns("Plant.Valve", day, end, "6h")
    assert len(cols) == len(pv.values) == 3
    assert cols.values.tolist() == [float(v.value) for v in pv.values]  # type: ignore[arg-type]
    assert all(
        (q == COLUMN_QUALITY_GOOD) == (v.quality is Quality.GOOD)
        for q, v in zip(cols.qualities.tolist(), pv.values, strict=True)
    )

    bulk = client.interpolated_values_columns(["Plant.Valve", "Plant.Missing"], day, end, "6h")
    assert isinstance(bulk[0], PointColumns)
    assert bulk[0] == cols
    assert isinstance(bulk[1], PointError)
    assert bulk[1].kind is PointErrorKind.NOT_FOUND
