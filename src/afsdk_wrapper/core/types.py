"""ラッパーのデータ型（AF SDK に依存しない不変の値オブジェクト）。

すべて Rust（afsdk_wrapper._rust）の PyO3 クラスを公開する（docs/data-types.md）。
"""

from afsdk_wrapper._rust import (
    COLUMN_FLAG_ANNOTATED,
    COLUMN_FLAG_NUMERIC,
    COLUMN_FLAG_SUBSTITUTED,
    COLUMN_QUALITY_BAD,
    COLUMN_QUALITY_GOOD,
    COLUMN_QUALITY_QUESTIONABLE,
    AttributeInfo,
    AttributeValue,
    BoundaryType,
    CalculationBasis,
    ChunkCursorStep,
    CursorBoundary,
    DigitalState,
    ElementInfo,
    PageType,
    PIValue,
    PointColumns,
    PointError,
    PointErrorKind,
    PointInfo,
    PointSummaries,
    PointSummaryColumns,
    PointType,
    PointValue,
    PointValues,
    Quality,
    RetrievalMode,
    StatusFlags,
    SummaryType,
    TimestampCalculation,
)

PIValueData = float | int | str | bool | DigitalState
"""PIValue.value が取りうる値の型。"""


ValueResult = PointValue | PointError
"""単一値の取得結果（Rust の Result<PointValue, PointError>）。"""

ValuesResult = PointValues | PointError
"""値の取得結果（Rust の Result<PointValues, PointError>）。"""

ColumnsResult = PointColumns | PointError
"""列指向の取得結果（Rust の Result<PointColumns, PointError>）。"""

SummariesResult = PointSummaries | PointError
"""サマリーの取得結果（Rust の Result<PointSummaries, PointError>）。"""

SummaryColumnsResult = PointSummaryColumns | PointError
"""列指向のサマリーの取得結果（Rust の Result<PointSummaryColumns, PointError>）。"""


__all__ = [
    "COLUMN_FLAG_ANNOTATED",
    "COLUMN_FLAG_NUMERIC",
    "COLUMN_FLAG_SUBSTITUTED",
    "COLUMN_QUALITY_BAD",
    "COLUMN_QUALITY_GOOD",
    "COLUMN_QUALITY_QUESTIONABLE",
    "AttributeInfo",
    "AttributeValue",
    "BoundaryType",
    "CalculationBasis",
    "ChunkCursorStep",
    "ColumnsResult",
    "CursorBoundary",
    "DigitalState",
    "ElementInfo",
    "PIValue",
    "PIValueData",
    "PageType",
    "PointColumns",
    "PointError",
    "PointErrorKind",
    "PointInfo",
    "PointSummaries",
    "PointSummaryColumns",
    "PointType",
    "PointValue",
    "PointValues",
    "Quality",
    "RetrievalMode",
    "StatusFlags",
    "SummariesResult",
    "SummaryColumnsResult",
    "SummaryType",
    "TimestampCalculation",
    "ValueResult",
    "ValuesResult",
]
