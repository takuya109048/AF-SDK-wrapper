"""PyO3 拡張モジュール `afsdk_wrapper._rust` の型スタブ。

列挙型とデータ型は Rust の PyO3 クラスで、Python の enum.Enum・dataclass と同じように使える
（crates/afsdk-python/README.md）。
"""

from collections.abc import Buffer, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import ClassVar, Never, final

@final
class Quality:
    """値の品質。"""

    GOOD: ClassVar[Quality]
    QUESTIONABLE: ClassVar[Quality]
    BAD: ClassVar[Quality]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class PointType:
    """PI Point のデータ型（AF SDK の PIPointType に対応）。"""

    NULL: ClassVar[PointType]
    INT16: ClassVar[PointType]
    INT32: ClassVar[PointType]
    FLOAT16: ClassVar[PointType]
    FLOAT32: ClassVar[PointType]
    FLOAT64: ClassVar[PointType]
    DIGITAL: ClassVar[PointType]
    TIMESTAMP: ClassVar[PointType]
    STRING: ClassVar[PointType]
    BLOB: ClassVar[PointType]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class SummaryType:
    """サマリーの種別。複数指定は frozenset[SummaryType] で表す。"""

    TOTAL: ClassVar[SummaryType]
    AVERAGE: ClassVar[SummaryType]
    MINIMUM: ClassVar[SummaryType]
    MAXIMUM: ClassVar[SummaryType]
    RANGE: ClassVar[SummaryType]
    STD_DEV: ClassVar[SummaryType]
    POPULATION_STD_DEV: ClassVar[SummaryType]
    COUNT: ClassVar[SummaryType]
    PERCENT_GOOD: ClassVar[SummaryType]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class PointErrorKind:
    """PI Point 単位の失敗の種類。"""

    NOT_FOUND: ClassVar[PointErrorKind]
    DATA_ERROR: ClassVar[PointErrorKind]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class CalculationBasis:
    """サマリーの計算方法（AF SDK の AFCalculationBasis に対応）。"""

    TIME_WEIGHTED: ClassVar[CalculationBasis]
    EVENT_WEIGHTED: ClassVar[CalculationBasis]
    TIME_WEIGHTED_CONTINUOUS: ClassVar[CalculationBasis]
    TIME_WEIGHTED_DISCRETE: ClassVar[CalculationBasis]
    EVENT_WEIGHTED_EXCLUDE_MOST_RECENT_EVENT: ClassVar[CalculationBasis]
    EVENT_WEIGHTED_EXCLUDE_EARLIEST_EVENT: ClassVar[CalculationBasis]
    EVENT_WEIGHTED_INCLUDE_BOTH_ENDS: ClassVar[CalculationBasis]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class TimestampCalculation:
    """サマリーのタイムスタンプの決め方（AF SDK の AFTimestampCalculation に対応）。"""

    AUTO: ClassVar[TimestampCalculation]
    EARLIEST_TIME: ClassVar[TimestampCalculation]
    MOST_RECENT_TIME: ClassVar[TimestampCalculation]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class BoundaryType:
    """記録値の範囲の端の扱い（AF SDK の AFBoundaryType に対応）。"""

    INSIDE: ClassVar[BoundaryType]
    OUTSIDE: ClassVar[BoundaryType]
    INTERPOLATED: ClassVar[BoundaryType]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class RetrievalMode:
    """単一記録値の取得モード（AF SDK の AFRetrievalMode に対応）。"""

    AUTO: ClassVar[RetrievalMode]
    AT_OR_BEFORE: ClassVar[RetrievalMode]
    AT_OR_AFTER: ClassVar[RetrievalMode]
    EXACT: ClassVar[RetrievalMode]
    BEFORE: ClassVar[RetrievalMode]
    AFTER: ClassVar[RetrievalMode]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class PageType:
    """一括取得のページング方法（AF SDK の PIPageType に対応）。"""

    TAG_COUNT: ClassVar[PageType]
    EVENT_COUNT: ClassVar[PageType]

    def __init__(self, value: str) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> str: ...

@final
class CursorBoundary:
    """チャンク・カーソル分割の境界状態（前回チャンク末尾の時刻と出力済み件数）。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, timestamp_us: int, count_at_timestamp: int) -> None: ...
    @property
    def timestamp_us(self) -> int: ...
    @property
    def count_at_timestamp(self) -> int: ...

@final
class ChunkCursorStep:
    """1 チャンク分の境界重複除去・進行判定の結果。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(
        self, skip_count: int, next_boundary: CursorBoundary | None, has_more: bool
    ) -> None: ...
    @property
    def skip_count(self) -> int: ...
    @property
    def next_boundary(self) -> CursorBoundary | None: ...
    @property
    def has_more(self) -> bool: ...

@final
class StatusFlags:
    """値の状態から求めた品質とフラグ。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, quality: Quality, substituted: bool, annotated: bool) -> None: ...
    @property
    def quality(self) -> Quality: ...
    @property
    def substituted(self) -> bool: ...
    @property
    def annotated(self) -> bool: ...

@final
class DigitalState:
    """デジタルステート（SYSTEM デジタルステートを含む）。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, name: str, code: int) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def code(self) -> int: ...

@final
class PointInfo:
    """PI Point の情報。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, name: str, point_type: PointType, step: bool) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def point_type(self) -> PointType: ...
    @property
    def step(self) -> bool: ...

@final
class ElementInfo:
    """AF の要素の情報。path は \\\\PI System\\データベース\\要素 の完全なパス。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, name: str, path: str, description: str, has_children: bool) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def path(self) -> str: ...
    @property
    def description(self) -> str: ...
    @property
    def has_children(self) -> bool: ...

@final
class AttributeInfo:
    """AF の属性の情報。pi_point は PI Point データ参照のタグ名（なければ None）。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(
        self, name: str, path: str, description: str, has_children: bool, pi_point: str | None
    ) -> None: ...
    @property
    def name(self) -> str: ...
    @property
    def path(self) -> str: ...
    @property
    def description(self) -> str: ...
    @property
    def has_children(self) -> bool: ...
    @property
    def pi_point(self) -> str | None: ...

@final
class PointError:
    """PI Point 単位の失敗。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, point_name: str, kind: PointErrorKind, message: str) -> None: ...
    @property
    def point_name(self) -> str: ...
    @property
    def kind(self) -> PointErrorKind: ...
    @property
    def message(self) -> str: ...

@final
class PIValue:
    """時系列の 1 値。timestamp はタイムゾーン付きの UTC。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(
        self,
        timestamp: datetime,
        value: float | int | str | bool | DigitalState,
        quality: Quality = ...,
        substituted: bool = ...,
        annotated: bool = ...,
    ) -> None: ...
    @property
    def timestamp(self) -> datetime: ...
    @property
    def value(self) -> float | int | str | bool | DigitalState: ...
    @property
    def quality(self) -> Quality: ...
    @property
    def substituted(self) -> bool: ...
    @property
    def annotated(self) -> bool: ...

@final
class PointValue:
    """1 つの PI Point の単一値。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, point_name: str, value: PIValue) -> None: ...
    @property
    def point_name(self) -> str: ...
    @property
    def value(self) -> PIValue: ...

@final
class PointValues:
    """1 つの PI Point の値の列。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, point_name: str, values: Iterable[PIValue]) -> None: ...
    @property
    def point_name(self) -> str: ...
    @property
    def values(self) -> tuple[PIValue, ...]: ...

COLUMN_QUALITY_BAD: int
COLUMN_QUALITY_QUESTIONABLE: int
COLUMN_QUALITY_GOOD: int
COLUMN_FLAG_SUBSTITUTED: int
COLUMN_FLAG_ANNOTATED: int
COLUMN_FLAG_NUMERIC: int

@final
class PointColumns:
    """1 つの PI Point の値の列指向表現（読み取り専用 1D memoryview）。"""

    __hash__: ClassVar[None]  # type: ignore[assignment]

    def __init__(self, _never: Never, /) -> None: ...
    @property
    def point_name(self) -> str: ...
    @property
    def timestamps_us(self) -> memoryview: ...
    @property
    def values(self) -> memoryview: ...
    @property
    def qualities(self) -> memoryview: ...
    @property
    def flags(self) -> memoryview: ...
    def __len__(self) -> int: ...

@final
class PointSummaryColumns:
    """1 つの PI Point のサマリーを種別ごとの PointColumns で保持する列指向表現。"""

    __hash__: ClassVar[None]  # type: ignore[assignment]
    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, point_name: str, summaries: Mapping[SummaryType, PointColumns]) -> None: ...
    @property
    def point_name(self) -> str: ...
    @property
    def summaries(self) -> Mapping[SummaryType, PointColumns]: ...

@final
class PointSummaries:
    """1 つの PI Point のサマリー。summaries は種別ごとの値の列。"""

    __hash__: ClassVar[None]  # type: ignore[assignment]
    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(
        self, point_name: str, summaries: Mapping[SummaryType, tuple[PIValue, ...]]
    ) -> None: ...
    @property
    def point_name(self) -> str: ...
    @property
    def summaries(self) -> Mapping[SummaryType, tuple[PIValue, ...]]: ...

@final
class AttributeValue:
    """AF の属性の値。値が null の属性では value が None。"""

    __match_args__: ClassVar[tuple[str, ...]]

    def __init__(self, attribute_path: str, value: PIValue | None) -> None: ...
    @property
    def attribute_path(self) -> str: ...
    @property
    def value(self) -> PIValue | None: ...

def quality_from_status(status: int) -> StatusFlags: ...
def utc_seconds(time: datetime) -> float: ...
def interval_seconds(interval: timedelta) -> float: ...
def datetime_from_utc_seconds(seconds: float) -> datetime: ...
def pi_value_from_parts(
    utc_seconds: float, value: float | int | str | bool | DigitalState, status: int
) -> PIValue: ...
def pi_values_from_parts(
    utc_seconds: Sequence[float],
    values: Sequence[float | int | str | bool | DigitalState],
    statuses: Sequence[int],
) -> tuple[PIValue, ...]: ...
def point_values_from_parts(
    point_name: str,
    utc_seconds: Sequence[float],
    values: Sequence[float | int | str | bool | DigitalState],
    statuses: Sequence[int],
) -> PointValues: ...
def point_columns_from_parts(
    point_name: str,
    utc_seconds: Sequence[float],
    values: Sequence[float | int | str | bool | DigitalState | None],
    statuses: Sequence[int],
) -> PointColumns: ...
def point_columns_from_buffers(
    point_name: str,
    timestamps_us: Buffer,
    values: Buffer,
    qualities: Buffer,
    flags: Buffer,
) -> PointColumns: ...
def point_columns_batch_from_buffers(
    point_names: Sequence[str],
    offsets: Buffer,
    timestamps_us: Buffer,
    values: Buffer,
    qualities: Buffer,
    flags: Buffer,
) -> tuple[PointColumns, ...]: ...
def slice_point_columns(
    columns: PointColumns, start: int, end: int | None = None
) -> PointColumns: ...
def reverse_point_columns(columns: PointColumns) -> PointColumns: ...
def concat_point_columns(chunks: Iterable[PointColumns]) -> PointColumns: ...
def point_summary_columns_from_parts(
    point_name: str, summary_types: Sequence[int], columns: Iterable[PointColumns]
) -> PointSummaryColumns: ...
def concat_point_summary_columns(chunks: Iterable[PointSummaryColumns]) -> PointSummaryColumns: ...
def point_summary_columns_from_value_parts(
    point_name: str,
    summary_types: Sequence[int],
    counts: Sequence[int],
    utc_seconds: Sequence[float],
    values: Sequence[float | int | str | bool | DigitalState | None],
    statuses: Sequence[int],
) -> PointSummaryColumns: ...
def point_summary_columns_batch_from_buffers(
    point_names: Sequence[str],
    summary_types: Sequence[int],
    offsets: Buffer,
    timestamps_us: Buffer,
    values: Buffer,
    qualities: Buffer,
    flags: Buffer,
) -> tuple[PointSummaryColumns, ...]: ...
def point_summaries_from_parts(
    point_name: str, summary_types: Sequence[int], values: Sequence[tuple[PIValue, ...]]
) -> PointSummaries: ...
def check_positive(name: str, value: int) -> None: ...
def check_monotonic_times(utc_seconds: Sequence[float]) -> None: ...
def parse_element_path(path: str) -> str: ...
def parse_attribute_path(path: str) -> tuple[str, str]: ...
def parse_asset_path(path: str) -> tuple[str, str | None]: ...
def point_type_from_af_value(value: int) -> PointType: ...
def summary_type_from_af_value(value: int) -> SummaryType: ...
def summary_types_af_value(types: Iterable[SummaryType]) -> int: ...
def calculation_basis_af_value(basis: CalculationBasis) -> int: ...
def timestamp_calculation_af_value(timestamp: TimestampCalculation) -> int: ...
def boundary_type_af_value(boundary: BoundaryType) -> int: ...
def retrieval_mode_af_value(mode: RetrievalMode) -> int: ...
def page_type_af_value(page_type: PageType) -> int: ...
def plan_time_windows(
    start: datetime,
    end: datetime,
    window: timedelta,
    *,
    min_last_window: timedelta | None = None,
) -> tuple[tuple[datetime, datetime], ...]: ...
def check_interpolated_window(
    start: datetime,
    end: datetime,
    interval: timedelta,
    window: timedelta,
) -> None: ...
def check_summary_window(
    start: datetime,
    end: datetime,
    duration: timedelta,
    window: timedelta,
    basis: CalculationBasis,
) -> timedelta | None: ...
def advance_chunk_cursor(
    timestamps_us: Buffer | Sequence[int],
    previous: CursorBoundary | None = None,
    *,
    descending: bool = False,
    max_count: int | None = None,
) -> ChunkCursorStep: ...
def order_result_indices(
    requested: Sequence[str], result_names: Sequence[str]
) -> list[int | PointError]: ...
def order_results[T: (PointValue, PointValues, PointColumns, PointSummaries, PointSummaryColumns)](
    requested: Sequence[str], results: Sequence[T | PointError]
) -> tuple[T | PointError, ...]: ...
