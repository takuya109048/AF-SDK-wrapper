"""純粋なドメインロジック（I/O・外部依存禁止、Rust 移植対象）。

仕様は core/README.md を参照。
"""

from afsdk_wrapper.core.errors import AfsdkWrapperError, InvalidArgumentError
from afsdk_wrapper.core.ordering import order_results
from afsdk_wrapper.core.status import quality_from_status
from afsdk_wrapper.core.types import (
    BoundaryType,
    CalculationBasis,
    DigitalState,
    PIValue,
    PIValueData,
    PointError,
    PointErrorKind,
    PointInfo,
    PointSummaries,
    PointType,
    PointValues,
    Quality,
    StatusFlags,
    SummariesResult,
    SummaryType,
    TimestampCalculation,
    ValuesResult,
)

__all__ = [
    "AfsdkWrapperError",
    "BoundaryType",
    "CalculationBasis",
    "DigitalState",
    "InvalidArgumentError",
    "PIValue",
    "PIValueData",
    "PointError",
    "PointErrorKind",
    "PointInfo",
    "PointSummaries",
    "PointType",
    "PointValues",
    "Quality",
    "StatusFlags",
    "SummariesResult",
    "SummaryType",
    "TimestampCalculation",
    "ValuesResult",
    "order_results",
    "quality_from_status",
]
