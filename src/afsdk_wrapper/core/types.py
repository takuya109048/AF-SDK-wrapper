"""ラッパーのデータ型（AF SDK に依存しない不変の値オブジェクト）。

Rust の struct / enum に 1 対 1 で写像できる形にする（core/README.md の「データ型」）。
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from afsdk_wrapper.core.errors import InvalidArgumentError


class Quality(Enum):
    """値の品質。"""

    GOOD = "good"
    QUESTIONABLE = "questionable"
    BAD = "bad"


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


class PointType(Enum):
    """PI Point のデータ型（AF SDK の PIPointType に対応）。"""

    NULL = "null"
    INT16 = "int16"
    INT32 = "int32"
    FLOAT16 = "float16"
    FLOAT32 = "float32"
    FLOAT64 = "float64"
    DIGITAL = "digital"
    TIMESTAMP = "timestamp"
    STRING = "string"
    BLOB = "blob"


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


class SummaryType(Enum):
    """サマリーの種別。複数指定は frozenset[SummaryType] で表す。"""

    TOTAL = "total"
    AVERAGE = "average"
    MINIMUM = "minimum"
    MAXIMUM = "maximum"
    RANGE = "range"
    STD_DEV = "std_dev"
    POPULATION_STD_DEV = "population_std_dev"
    COUNT = "count"
    PERCENT_GOOD = "percent_good"


@dataclass(frozen=True)
class PointSummaries:
    """1 つの PI Point のサマリー。summaries は種別ごとの値の列。"""

    point_name: str
    summaries: Mapping[SummaryType, tuple[PIValue, ...]]


class PointErrorKind(Enum):
    """PI Point 単位の失敗の種類。"""

    NOT_FOUND = "not_found"
    DATA_ERROR = "data_error"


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


class CalculationBasis(Enum):
    """サマリーの計算方法（AF SDK の AFCalculationBasis に対応）。"""

    TIME_WEIGHTED = "time_weighted"
    EVENT_WEIGHTED = "event_weighted"
    TIME_WEIGHTED_CONTINUOUS = "time_weighted_continuous"
    TIME_WEIGHTED_DISCRETE = "time_weighted_discrete"
    EVENT_WEIGHTED_EXCLUDE_MOST_RECENT_EVENT = "event_weighted_exclude_most_recent_event"
    EVENT_WEIGHTED_EXCLUDE_EARLIEST_EVENT = "event_weighted_exclude_earliest_event"
    EVENT_WEIGHTED_INCLUDE_BOTH_ENDS = "event_weighted_include_both_ends"


class TimestampCalculation(Enum):
    """サマリーのタイムスタンプの決め方（AF SDK の AFTimestampCalculation に対応）。"""

    AUTO = "auto"
    EARLIEST_TIME = "earliest_time"
    MOST_RECENT_TIME = "most_recent_time"


class BoundaryType(Enum):
    """記録値の範囲の端の扱い（AF SDK の AFBoundaryType に対応）。"""

    INSIDE = "inside"
    OUTSIDE = "outside"
    INTERPOLATED = "interpolated"


class RetrievalMode(Enum):
    """単一記録値の取得モード（AF SDK の AFRetrievalMode に対応）。"""

    AUTO = "auto"
    AT_OR_BEFORE = "at_or_before"
    AT_OR_AFTER = "at_or_after"
    EXACT = "exact"
    BEFORE = "before"
    AFTER = "after"
