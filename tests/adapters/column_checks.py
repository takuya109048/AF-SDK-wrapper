"""列指向の取得結果を PIValue 版の結果と比べるテスト用の検査。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from afsdk_wrapper.core import (
    COLUMN_FLAG_ANNOTATED,
    COLUMN_FLAG_NUMERIC,
    COLUMN_FLAG_SUBSTITUTED,
    COLUMN_QUALITY_BAD,
    COLUMN_QUALITY_GOOD,
    COLUMN_QUALITY_QUESTIONABLE,
    DigitalState,
    PIValue,
    PointColumns,
    PointSummaries,
    PointSummaryColumns,
    PointValues,
    Quality,
)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_QUALITY_COLUMN = {
    Quality.GOOD: COLUMN_QUALITY_GOOD,
    Quality.QUESTIONABLE: COLUMN_QUALITY_QUESTIONABLE,
    Quality.BAD: COLUMN_QUALITY_BAD,
}


def assert_columns_match_values(columns: PointColumns, values: Sequence[PIValue]) -> None:
    """列指向の結果が PIValue の列と同じ時刻・数値・品質・フラグであることを確かめる。"""
    assert columns.timestamps_us.tolist() == [
        (value.timestamp - EPOCH) // timedelta(microseconds=1) for value in values
    ]
    for column_value, value in zip(columns.values.tolist(), values, strict=True):
        if isinstance(value.value, DigitalState | str):
            assert math.isnan(column_value)
        else:
            assert column_value == float(value.value)
    assert columns.qualities.tolist() == [_QUALITY_COLUMN[value.quality] for value in values]
    expected_flags = []
    for value in values:
        flags = 0 if isinstance(value.value, DigitalState | str) else COLUMN_FLAG_NUMERIC
        if value.substituted:
            flags |= COLUMN_FLAG_SUBSTITUTED
        if value.annotated:
            flags |= COLUMN_FLAG_ANNOTATED
        expected_flags.append(flags)
    assert columns.flags.tolist() == expected_flags


def assert_summary_columns_match(actual: PointSummaryColumns, expected: PointSummaries) -> None:
    assert actual.point_name == expected.point_name
    assert list(actual.summaries) == list(expected.summaries)
    for summary_type, values in expected.summaries.items():
        assert_columns_match_values(actual.summaries[summary_type], values)


def assert_point_columns_match(actual: PointColumns, expected: PointValues) -> None:
    assert actual.point_name == expected.point_name
    assert_columns_match_values(actual, expected.values)
