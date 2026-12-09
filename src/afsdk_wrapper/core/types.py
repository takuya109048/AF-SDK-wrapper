"""ラッパーのデータ型（AF SDK に依存しない不変の値オブジェクト）。

すべて Rust（afsdk_wrapper._rust）の PyO3 クラスを公開する（core/README.md の「データ型」）。
"""

from afsdk_wrapper._rust import (
    AttributeInfo,
    AttributeValue,
    BoundaryType,
    CalculationBasis,
    DigitalState,
    ElementInfo,
    PIValue,
    PointError,
    PointErrorKind,
    PointInfo,
    PointSummaries,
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

SummariesResult = PointSummaries | PointError
"""サマリーの取得結果（Rust の Result<PointSummaries, PointError>）。"""


__all__ = [
    "AttributeInfo",
    "AttributeValue",
    "BoundaryType",
    "CalculationBasis",
    "DigitalState",
    "ElementInfo",
    "PIValue",
    "PIValueData",
    "PointError",
    "PointErrorKind",
    "PointInfo",
    "PointSummaries",
    "PointType",
    "PointValue",
    "PointValues",
    "Quality",
    "RetrievalMode",
    "StatusFlags",
    "SummariesResult",
    "SummaryType",
    "TimestampCalculation",
    "ValueResult",
    "ValuesResult",
]
