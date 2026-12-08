"""純粋なドメインロジック（I/O・外部依存禁止、Rust 移植対象）。

仕様は core/README.md を参照。
"""

from afsdk_wrapper.core.errors import AfsdkWrapperError, InvalidArgumentError
from afsdk_wrapper.core.ordering import order_results
from afsdk_wrapper.core.status import quality_from_status
from afsdk_wrapper.core.types import (
    AttributeInfo,
    AttributeValue,
    BoundaryType,
    CalculationBasis,
    DigitalState,
    ElementInfo,
    PIValue,
    PIValueData,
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
    SummariesResult,
    SummaryType,
    TimestampCalculation,
    ValueResult,
    ValuesResult,
)

__all__ = [
    "AfsdkWrapperError",
    "AttributeInfo",
    "AttributeValue",
    "BoundaryType",
    "CalculationBasis",
    "DigitalState",
    "ElementInfo",
    "InvalidArgumentError",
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
    "order_results",
    "quality_from_status",
]
