"""ラッパーのデータ型（AF SDK に依存しない不変の値オブジェクト）。

列挙型と、文字列・真偽値・列挙型だけを持つデータ型は Rust（afsdk_wrapper._rust）の実装を
公開する。残りの dataclass は Rust の struct に 1 対 1 で写像できる形にし、Rust へ順に移す
（core/README.md の「Rust 移行」）。
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from afsdk_wrapper._rust import (
    AttributeInfo,
    BoundaryType,
    CalculationBasis,
    DigitalState,
    ElementInfo,
    PointError,
    PointErrorKind,
    PointInfo,
    PointType,
    Quality,
    RetrievalMode,
    StatusFlags,
    SummaryType,
    TimestampCalculation,
)
from afsdk_wrapper.core.errors import InvalidArgumentError

PIValueData = float | int | str | bool | DigitalState
"""PIValue.value が取りうる値の型。"""


@dataclass(frozen=True)
class PIValue:
    """時系列の 1 値。timestamp はタイムゾーン付きの UTC。"""

    timestamp: datetime
    value: PIValueData
    quality: Quality = Quality.GOOD
    substituted: bool = False
    annotated: bool = False

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() != timedelta(0):
            raise InvalidArgumentError("timestamp must be a timezone-aware UTC datetime")


@dataclass(frozen=True)
class PointValue:
    """1 つの PI Point の単一値。"""

    point_name: str
    value: PIValue


@dataclass(frozen=True)
class AttributeValue:
    """AF の属性の値。値が null の属性では value が None。"""

    attribute_path: str
    value: PIValue | None


@dataclass(frozen=True)
class PointValues:
    """1 つの PI Point の値の列。"""

    point_name: str
    values: tuple[PIValue, ...]


@dataclass(frozen=True)
class PointSummaries:
    """1 つの PI Point のサマリー。summaries は種別ごとの値の列。"""

    point_name: str
    summaries: Mapping[SummaryType, tuple[PIValue, ...]]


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
