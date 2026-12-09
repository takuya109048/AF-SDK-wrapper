"""ラッパーのデータ型（AF SDK に依存しない不変の値オブジェクト）。

列挙型は Rust（afsdk_wrapper._rust）の実装を公開する。dataclass は Rust の struct に
1 対 1 で写像できる形にし、Rust へ順に移す（core/README.md の「Rust 移行」）。
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from afsdk_wrapper._rust import (
    BoundaryType,
    CalculationBasis,
    PointErrorKind,
    PointType,
    Quality,
    RetrievalMode,
    SummaryType,
    TimestampCalculation,
)
from afsdk_wrapper.core.errors import InvalidArgumentError


@dataclass(frozen=True)
class StatusFlags:
    """値の状態から求めた品質とフラグ。"""

    quality: Quality
    substituted: bool
    annotated: bool


@dataclass(frozen=True)
class DigitalState:
    """デジタルステート（SYSTEM デジタルステートを含む）。"""

    name: str
    code: int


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
class PointInfo:
    """PI Point の情報。"""

    name: str
    point_type: PointType
    step: bool


@dataclass(frozen=True)
class PointValue:
    """1 つの PI Point の単一値。"""

    point_name: str
    value: PIValue


@dataclass(frozen=True)
class ElementInfo:
    """AF の要素の情報。path は \\\\PI System\\データベース\\要素 の完全なパス。"""

    name: str
    path: str
    description: str
    has_children: bool


@dataclass(frozen=True)
class AttributeInfo:
    """AF の属性の情報。path は要素のパスに |属性 を続けた完全なパス。

    pi_point は PI Point データ参照のタグ名（PI Point データ参照でなければ None）。
    """

    name: str
    path: str
    description: str
    has_children: bool
    pi_point: str | None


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


@dataclass(frozen=True)
class PointError:
    """PI Point 単位の失敗。"""

    point_name: str
    kind: PointErrorKind
    message: str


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
