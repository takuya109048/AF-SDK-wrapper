"""公開 API: PIClient・ResolvedPoints（docs/api.md の「PIClient」）。

import 時に OSIsoft.AF を読み込むため、本番では先に load_afsdk() を呼ぶ。
"""

from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import overload

from OSIsoft.AF import AFListResults
from OSIsoft.AF.Asset import AFValue, AFValues
from OSIsoft.AF.Data import AFBoundaryType, AFSummaryTypes
from OSIsoft.AF.PI import (
    PIPageType,
    PIPagingConfiguration,
    PIPoint,
    PIPointList,
    PIServer,
    PIServers,
)
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan
from System import TimeSpan
from System.Collections.Generic import Dictionary, List

from afsdk_wrapper.adapters import bridge, convert
from afsdk_wrapper.adapters.convert import IntervalInput, TimeInput
from afsdk_wrapper.adapters.errors import (
    PointDataError,
    PointNotFoundError,
    ServerNotFoundError,
)
from afsdk_wrapper.adapters.net_errors import translate_errors
from afsdk_wrapper.core import (
    BoundaryType,
    CalculationBasis,
    ColumnsResult,
    CursorBoundary,
    InvalidArgumentError,
    PageType,
    PIValue,
    PointColumns,
    PointError,
    PointErrorKind,
    PointInfo,
    PointSummaries,
    PointSummaryColumns,
    PointValue,
    PointValues,
    RetrievalMode,
    SummariesResult,
    SummaryColumnsResult,
    SummaryType,
    TimestampCalculation,
    ValueResult,
    ValuesResult,
    advance_chunk_cursor,
    check_monotonic_times,
    check_positive,
    check_summary_window,
    concat_point_columns,
    concat_point_summary_columns,
    order_result_indices,
    order_results,
    plan_time_windows,
    point_columns_from_parts,
    point_summaries_from_parts,
    slice_point_columns,
    utc_seconds,
)

Tags = list[str] | tuple[str, ...]
"""複数のタグ名（一括取得）。"""

DEFAULT_PAGE_SIZE = 1000

_UTC_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_ASCII_LOWER = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "abcdefghijklmnopqrstuvwxyz",
)


def _ascii_lower(value: str) -> str:
    """Rust の to_ascii_lowercase() と一致する ASCII 小文字化。"""
    return value.translate(_ASCII_LOWER)


def _datetime_from_us(timestamp_us: int) -> datetime:
    """UTC エポックからのマイクロ秒をタイムゾーン付き UTC datetime に戻す。"""
    return _UTC_EPOCH + timedelta(microseconds=timestamp_us)


def _datetime_to_us(dt: datetime) -> int:
    """UTC の datetime を UNIX エポックからの整数マイクロ秒にする。"""
    return (dt - _UTC_EPOCH) // timedelta(microseconds=1)


def _check_max_concurrency(max_concurrency: int) -> None:
    """有界並列度 max_concurrency が 1..=MAX_CONCURRENCY の整数か検証する。"""
    check_positive("max_concurrency", max_concurrency)
    if max_concurrency > bridge.MAX_CONCURRENCY:
        raise InvalidArgumentError(f"max_concurrency must be at most {bridge.MAX_CONCURRENCY}")


def _trim_descending_past_end(columns: PointColumns, end_us: int) -> PointColumns:
    """降順の RecordedValuesByCount 結果から end_us より前の要素を末尾から切り落とす。"""
    ts_view = columns.timestamps_us
    stop = len(ts_view)
    while stop > 0 and ts_view[stop - 1] < end_us:
        stop -= 1
    return slice_point_columns(columns, 0, stop)


class ResolvedPoints:
    """PIPoint.FindPIPoints の解決結果と PIPointList を保持する不変ハンドル。

    PIClient.resolve_points() で生成し、複数期間・複数メソッドでタグ解決と
    PIPointList 構築を再利用する。
    """

    __slots__ = (
        "_server",
        "_server_key",
        "_requested_tags",
        "_found_points",
        "_found_tags",
        "_point_list",
        "_point_by_key",
        "_missing_errors",
        "_missing_tags",
    )

    def __init__(
        self,
        server: PIServer,
        requested_tags: tuple[str, ...],
        found_points: tuple[PIPoint, ...],
        point_list: PIPointList,
        point_by_key: dict[str, PIPoint],
        missing_errors: tuple[PointError, ...],
    ) -> None:
        self._server = server
        self._server_key = _ascii_lower(server.Name)
        self._requested_tags = requested_tags
        self._found_points = found_points
        self._found_tags = tuple(point.Name for point in found_points)
        self._point_list = point_list
        self._point_by_key = point_by_key
        self._missing_errors = missing_errors
        self._missing_tags = tuple(error.point_name for error in missing_errors)

    @property
    def server_name(self) -> str:
        return self._server.Name

    @property
    def requested_tags(self) -> tuple[str, ...]:
        return self._requested_tags

    @property
    def found_tags(self) -> tuple[str, ...]:
        return self._found_tags

    @property
    def missing_tags(self) -> tuple[str, ...]:
        return self._missing_tags

    def __repr__(self) -> str:
        return (
            f"ResolvedPoints(server_name={self.server_name!r}, "
            f"found={len(self._found_tags)}, missing={len(self._missing_tags)})"
        )


BulkTags = Tags | ResolvedPoints
"""一括取得の対象: タグ名の列、または事前解決ハンドル ResolvedPoints。"""


def _build_paging_config(
    page_size: int,
    page_type: PageType,
    operation_timeout: timedelta | None,
) -> PIPagingConfiguration:
    """検証済みの新しい PIPagingConfiguration を 1 つ生成する。

    PIPagingConfiguration は Error プロパティに操作単位の失敗を保持するため、
    クライアント全体で使い回さず一括呼び出しごとに新規生成する。
    """
    check_positive("page_size", page_size)
    af_page_type = convert.to_af_page_type(page_type)
    timeout_span: TimeSpan | None = None
    if operation_timeout is not None:
        timeout_span = convert.to_net_time_span(operation_timeout)
        if timeout_span.TotalSeconds <= 0.0:
            raise InvalidArgumentError("operation_timeout must be greater than zero")
    with translate_errors():
        config = PIPagingConfiguration(af_page_type, page_size)
        if timeout_span is not None:
            config.OperationTimeoutOverride = timeout_span
        return config


def _resolve_time_bounds(start: TimeInput, end: TimeInput) -> tuple[datetime, datetime]:
    """start / end を UTC の datetime ペアに正規化する。"""
    if isinstance(start, datetime) and isinstance(end, datetime):
        # タイムゾーン付き・範囲の検査を Rust の utc_seconds で行う
        utc_seconds(start)
        utc_seconds(end)
        return start.astimezone(UTC), end.astimezone(UTC)
    time_range = convert.to_af_time_range(start, end)
    return convert.to_datetime(time_range.StartTime), convert.to_datetime(time_range.EndTime)


@dataclass(frozen=True, slots=True)
class _BulkPaging:
    """検証済みの一括取得のページング方法。

    make_config は一括呼び出しごとに新しい PIPagingConfiguration を作る（Error を呼び出しごとに
    分けるため）。parallel は C# ブリッジの有界並列取得に渡すページの種類・大きさ・
    タイムアウト秒で、並列取得を使わない場合は None。
    """

    make_config: Callable[[], PIPagingConfiguration]
    parallel: tuple[PIPageType, int, float] | None
    max_concurrency: int


@dataclass(frozen=True, slots=True)
class _Retrieval[T]:
    """検証済みの取得要求。単一タグ・一括の取得を遅延イテレータで返す関数の組。

    公開メソッドは呼び出し時に引数とページング設定を検証して作る。iter_* はイテレータをそのまま
    返し、iter_ の付かないメソッドはイテレータを読み切って結合する。
    """

    single: Callable[[PIPoint], Iterator[T]]
    bulk: Callable[[ResolvedPoints], Iterator[T | PointError]]


class PIClient:
    """PI Data Archive への接続。connect() で作る。"""

    __slots__ = ("_server", "_server_key", "_page_size", "_page_type", "_operation_timeout")

    def __init__(
        self,
        server: PIServer,
        page_size: int = DEFAULT_PAGE_SIZE,
        *,
        page_type: PageType = PageType.TAG_COUNT,
        operation_timeout: timedelta | None = None,
    ) -> None:
        # 接続時点でページング設定（TimeSpan 範囲を含む）を検証する
        _build_paging_config(page_size, page_type, operation_timeout)
        self._server = server
        self._server_key = _ascii_lower(server.Name)
        self._page_size = page_size
        self._page_type = page_type
        self._operation_timeout = operation_timeout

    @staticmethod
    def connect(
        server_name: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        *,
        page_type: PageType = PageType.TAG_COUNT,
        operation_timeout: timedelta | None = None,
    ) -> "PIClient":
        """PI Data Archive に接続する。server_name が None なら既定のサーバー。"""
        servers = PIServers()
        server = servers.DefaultPIServer if server_name is None else servers[server_name]
        if server is None:
            raise ServerNotFoundError(
                "no default PI Data Archive" if server_name is None else server_name
            )
        return PIClient(
            server,
            page_size,
            page_type=page_type,
            operation_timeout=operation_timeout,
        )

    @property
    def server_name(self) -> str:
        return self._server.Name

    @property
    def page_size(self) -> int:
        return self._page_size

    @property
    def page_type(self) -> PageType:
        return self._page_type

    @property
    def operation_timeout(self) -> timedelta | None:
        return self._operation_timeout

    def find_points(
        self, name_filter: str, source_filter: str | None = None
    ) -> tuple[PointInfo, ...]:
        """名前フィルター（* と ?）と Point Source フィルターで PI Point を検索する。"""
        with translate_errors():
            points = PIPoint.FindPIPoints(self._server, name_filter, source_filter, None)
            return tuple(convert.to_point_info(point) for point in points)

    def resolve_points(self, tags: Tags) -> ResolvedPoints:
        """タグ名の列を事前解決し、再利用可能な ResolvedPoints を返す。"""
        if isinstance(tags, str):
            raise InvalidArgumentError("tags must be a sequence of tag names, not str")
        requested = tuple(tags)
        if not requested:
            return ResolvedPoints(self._server, (), (), PIPointList(), {}, ())
        found = self._find_many(requested)
        unique_points: list[PIPoint] = []
        point_by_key: dict[str, PIPoint] = {}
        for point in found:
            key = _ascii_lower(point.Name)
            if key not in point_by_key:
                point_by_key[key] = point
                unique_points.append(point)
        found_names = [point.Name for point in unique_points]
        plan = order_result_indices(requested, found_names)
        seen_missing: set[str] = set()
        missing_errors: list[PointError] = []
        for item in plan:
            if isinstance(item, PointError):
                key = _ascii_lower(item.point_name)
                if key not in seen_missing:
                    seen_missing.add(key)
                    missing_errors.append(item)
        return ResolvedPoints(
            self._server,
            requested,
            tuple(unique_points),
            _point_list(unique_points),
            point_by_key,
            tuple(missing_errors),
        )

    @overload
    def current_value(self, tags: str) -> PointValue: ...
    @overload
    def current_value(self, tags: BulkTags) -> tuple[ValueResult, ...]: ...
    def current_value(self, tags: str | BulkTags) -> PointValue | tuple[ValueResult, ...]:
        """現在値。"""
        return self._single_value(
            tags,
            lambda point: point.CurrentValue(),
            lambda points: points.CurrentValue(),
        )

    @overload
    def recorded_value(
        self, tags: str, time: TimeInput, mode: RetrievalMode = ...
    ) -> PointValue: ...
    @overload
    def recorded_value(
        self, tags: BulkTags, time: TimeInput, mode: RetrievalMode = ...
    ) -> tuple[ValueResult, ...]: ...
    def recorded_value(
        self, tags: str | BulkTags, time: TimeInput, mode: RetrievalMode = RetrievalMode.AUTO
    ) -> PointValue | tuple[ValueResult, ...]:
        """指定時刻と取得モードに基づく 1 件の記録値。"""
        af_time = convert.to_af_time(time)
        af_mode = convert.to_af_retrieval_mode(mode)
        return self._single_value(
            tags,
            lambda point: point.RecordedValue(af_time, af_mode),
            lambda points: points.RecordedValue(af_time, af_mode),
        )

    @overload
    def recorded_values(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = ...,
        max_count: int = ...,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> PointValues: ...
    @overload
    def recorded_values(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = ...,
        max_count: int = ...,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ValuesResult, ...]: ...
    def recorded_values(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = BoundaryType.INSIDE,
        max_count: int = 0,
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
    ) -> PointValues | tuple[ValuesResult, ...]:
        """期間内の記録値。"""
        time_range = convert.to_af_time_range(start, end)
        af_boundary = convert.to_af_boundary_type(boundary)
        return self._values(
            tags,
            lambda point: point.RecordedValues(
                time_range, af_boundary, filter_expression, include_filtered, max_count
            ),
            lambda points, paging: points.RecordedValues(
                time_range,
                af_boundary,
                filter_expression,
                include_filtered,
                paging,
                max_count,
            ),
        )

    @overload
    def recorded_values_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = ...,
        max_count: int = ...,
        *,
        window: timedelta | None = ...,
        chunk_max_count: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> PointColumns: ...
    @overload
    def recorded_values_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = ...,
        max_count: int = ...,
        *,
        window: timedelta | None = ...,
        chunk_max_count: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> tuple[ColumnsResult, ...]: ...
    def recorded_values_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = BoundaryType.INSIDE,
        max_count: int = 0,
        *,
        window: timedelta | None = None,
        chunk_max_count: int | None = None,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        max_concurrency: int = 1,
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        """期間内の記録値を列指向の連続配列（PointColumns）で返す。

        window または chunk_max_count を指定すると、分割取得と境界重複除去の後に
        Rust の concat_point_columns で結合して返す。
        """
        _check_max_concurrency(max_concurrency)
        if window is None and chunk_max_count is None:
            time_range = convert.to_af_time_range(start, end)
            af_boundary = convert.to_af_boundary_type(boundary)
            if (
                not isinstance(tags, str)
                and max_concurrency > 1
                and bridge.is_parallel_bridge_loaded()
            ):
                resolved = self._ensure_resolved(tags)
                results: list[ColumnsResult] = []
                if resolved._found_points:
                    af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging()
                    af_ranges = convert.to_af_time_range_list((time_range,))
                    with translate_errors():
                        parallel = bridge.iter_parallel_recorded(
                            resolved._point_list,
                            af_ranges,
                            af_boundary,
                            filter_expression,
                            include_filtered,
                            max_count,
                            af_page_type,
                            eff_page_size,
                            timeout_sec,
                            max_concurrency,
                        )
                        if parallel is not None:
                            with closing(parallel):
                                results = [item for _, item in parallel]
                return order_results(resolved.requested_tags, results)
            return self._columns(
                tags,
                lambda point: point.RecordedValues(
                    time_range, af_boundary, filter_expression, include_filtered, max_count
                ),
                lambda points, paging: points.RecordedValues(
                    time_range,
                    af_boundary,
                    filter_expression,
                    include_filtered,
                    paging,
                    max_count,
                ),
            )
        if max_count < 0:
            raise InvalidArgumentError("max_count must be non-negative")
        if max_count > 0:
            raise InvalidArgumentError(
                "max_count cannot be combined with window or chunk_max_count"
            )
        windows, af_boundary, descending = _prepare_recorded_chunks(
            start, end, boundary, window, chunk_max_count
        )
        if isinstance(tags, str):
            point = self._find_one(tags)
            if max_concurrency > 1 and len(windows) > 1 and bridge.is_parallel_bridge_loaded():
                af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging()
                return _collect_single_columns(
                    point.Name,
                    _iter_single_recorded_parallel(
                        point,
                        windows,
                        af_boundary,
                        descending=descending,
                        chunk_max_count=chunk_max_count,
                        filter_expression=filter_expression,
                        include_filtered=include_filtered,
                        af_page_type=af_page_type,
                        page_size=eff_page_size,
                        timeout_seconds=timeout_sec,
                        max_concurrency=max_concurrency,
                    ),
                )
            return _collect_single_columns(
                point.Name,
                _iter_single_recorded_chunked(
                    point,
                    windows,
                    af_boundary,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                    include_filtered=include_filtered,
                ),
            )
        resolved = self._ensure_resolved(tags)
        if max_concurrency > 1 and bridge.is_parallel_bridge_loaded():
            af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging()
            return _collect_bulk_columns(
                resolved,
                _iter_bulk_recorded_parallel(
                    resolved,
                    windows,
                    af_boundary,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                    include_filtered=include_filtered,
                    af_page_type=af_page_type,
                    page_size=eff_page_size,
                    timeout_seconds=timeout_sec,
                    max_concurrency=max_concurrency,
                ),
            )
        return _collect_bulk_columns(
            resolved,
            _iter_bulk_recorded_chunked(
                resolved,
                windows,
                af_boundary,
                descending=descending,
                chunk_max_count=chunk_max_count,
                filter_expression=filter_expression,
                include_filtered=include_filtered,
                make_paging=self._make_paging_config,
            ),
        )

    @overload
    def iter_recorded_values_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = ...,
        *,
        window: timedelta | None = ...,
        chunk_max_count: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[PointColumns]: ...
    @overload
    def iter_recorded_values_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = ...,
        *,
        window: timedelta | None = ...,
        chunk_max_count: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[ColumnsResult]: ...
    def iter_recorded_values_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = BoundaryType.INSIDE,
        *,
        window: timedelta | None = None,
        chunk_max_count: int | None = None,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> Iterator[PointColumns] | Iterator[ColumnsResult]:
        """期間内の記録値を列指向チャンク（PointColumns）として遅延ストリーミングで返す。"""
        # 引数とページング設定は呼び出し時に即座に検証する
        _check_max_concurrency(max_concurrency)
        initial_paging = self._make_paging_config(
            page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
        )
        if window is None and chunk_max_count is None:
            time_range = convert.to_af_time_range(start, end)
            af_boundary = convert.to_af_boundary_type(boundary)
            if isinstance(tags, str):
                point = self._find_one(tags)
                return _iter_single_columns(
                    point.Name,
                    lambda: point.RecordedValues(
                        time_range, af_boundary, filter_expression, include_filtered, 0
                    ),
                )
            resolved = self._ensure_resolved(tags)
            if not resolved._found_points:
                return iter(resolved._missing_errors)
            if max_concurrency > 1 and bridge.is_parallel_bridge_loaded():
                af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging(
                    page_type=page_type,
                    page_size=page_size,
                    operation_timeout=operation_timeout,
                )
                af_ranges = convert.to_af_time_range_list((time_range,))
                return _iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_recorded(
                        resolved._point_list,
                        af_ranges,
                        af_boundary,
                        filter_expression,
                        include_filtered,
                        0,
                        af_page_type,
                        eff_page_size,
                        timeout_sec,
                        max_concurrency,
                    ),
                    resolved._missing_errors,
                )
            with translate_errors(initial_paging):
                stream = resolved._point_list.RecordedValues(
                    time_range, af_boundary, filter_expression, include_filtered, initial_paging, 0
                )
            return _iter_bulk_columns(stream, initial_paging, resolved._missing_errors)

        windows, af_boundary, descending = _prepare_recorded_chunks(
            start, end, boundary, window, chunk_max_count
        )
        if isinstance(tags, str):
            point = self._find_one(tags)
            if max_concurrency > 1 and len(windows) > 1 and bridge.is_parallel_bridge_loaded():
                af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging(
                    page_type=page_type,
                    page_size=page_size,
                    operation_timeout=operation_timeout,
                )
                return _iter_single_recorded_parallel(
                    point,
                    windows,
                    af_boundary,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                    include_filtered=include_filtered,
                    af_page_type=af_page_type,
                    page_size=eff_page_size,
                    timeout_seconds=timeout_sec,
                    max_concurrency=max_concurrency,
                )
            return _iter_single_recorded_chunked(
                point,
                windows,
                af_boundary,
                descending=descending,
                chunk_max_count=chunk_max_count,
                filter_expression=filter_expression,
                include_filtered=include_filtered,
            )
        resolved = self._ensure_resolved(tags)
        if max_concurrency > 1 and bridge.is_parallel_bridge_loaded():
            af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
            )
            return _iter_bulk_recorded_parallel(
                resolved,
                windows,
                af_boundary,
                descending=descending,
                chunk_max_count=chunk_max_count,
                filter_expression=filter_expression,
                include_filtered=include_filtered,
                af_page_type=af_page_type,
                page_size=eff_page_size,
                timeout_seconds=timeout_sec,
                max_concurrency=max_concurrency,
            )
        return _iter_bulk_recorded_chunked(
            resolved,
            windows,
            af_boundary,
            descending=descending,
            chunk_max_count=chunk_max_count,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            make_paging=lambda: self._make_paging_config(
                page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
            ),
        )

    @overload
    def recorded_values_by_count(
        self,
        tags: str,
        start: TimeInput,
        count: int,
        forward: bool = ...,
        boundary: BoundaryType = ...,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> PointValues: ...
    @overload
    def recorded_values_by_count(
        self,
        tags: BulkTags,
        start: TimeInput,
        count: int,
        forward: bool = ...,
        boundary: BoundaryType = ...,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ValuesResult, ...]: ...
    def recorded_values_by_count(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        count: int,
        forward: bool = True,
        boundary: BoundaryType = BoundaryType.INSIDE,
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
    ) -> PointValues | tuple[ValuesResult, ...]:
        """開始時刻から指定件数の記録値。"""
        check_positive("count", count)
        af_start = convert.to_af_time(start)
        af_boundary = convert.to_af_boundary_type(boundary)
        return self._values(
            tags,
            lambda point: point.RecordedValuesByCount(
                af_start, count, forward, af_boundary, filter_expression, include_filtered
            ),
            lambda points, paging: points.RecordedValuesByCount(
                af_start,
                count,
                forward,
                af_boundary,
                filter_expression,
                include_filtered,
                paging,
            ),
        )

    @overload
    def recorded_values_by_count_columns(
        self,
        tags: str,
        start: TimeInput,
        count: int,
        forward: bool = ...,
        boundary: BoundaryType = ...,
        *,
        chunk_max_count: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> PointColumns: ...
    @overload
    def recorded_values_by_count_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        count: int,
        forward: bool = ...,
        boundary: BoundaryType = ...,
        *,
        chunk_max_count: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> tuple[ColumnsResult, ...]: ...
    def recorded_values_by_count_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        count: int,
        forward: bool = True,
        boundary: BoundaryType = BoundaryType.INSIDE,
        *,
        chunk_max_count: int | None = None,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        max_concurrency: int = 1,
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        """開始時刻から指定件数の記録値を列指向の連続配列（PointColumns）で返す。

        chunk_max_count を指定すると 1 回の要求を chunk_max_count 件以下に分け、境界の重複を
        除いてから Rust の concat_point_columns で結合する。
        """
        retrieval = self._recorded_by_count_retrieval(
            start,
            count,
            forward,
            boundary,
            chunk_max_count=chunk_max_count,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency, parallel_method=bridge.PARALLEL_RECORDED_BY_COUNT
            ),
        )
        return self._collect_columns(tags, retrieval)

    @overload
    def iter_recorded_values_by_count_columns(
        self,
        tags: str,
        start: TimeInput,
        count: int,
        forward: bool = ...,
        boundary: BoundaryType = ...,
        *,
        chunk_max_count: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[PointColumns]: ...
    @overload
    def iter_recorded_values_by_count_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        count: int,
        forward: bool = ...,
        boundary: BoundaryType = ...,
        *,
        chunk_max_count: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[ColumnsResult]: ...
    def iter_recorded_values_by_count_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        count: int,
        forward: bool = True,
        boundary: BoundaryType = BoundaryType.INSIDE,
        *,
        chunk_max_count: int | None = None,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> Iterator[PointColumns] | Iterator[ColumnsResult]:
        """開始時刻から指定件数の記録値を列指向チャンク（PointColumns）として遅延ストリーミングで返す。"""
        retrieval = self._recorded_by_count_retrieval(
            start,
            count,
            forward,
            boundary,
            chunk_max_count=chunk_max_count,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_RECORDED_BY_COUNT,
            ),
        )
        return self._iterate(tags, retrieval)

    @overload
    def interpolated_value(self, tags: str, time: TimeInput) -> PointValue: ...
    @overload
    def interpolated_value(self, tags: BulkTags, time: TimeInput) -> tuple[ValueResult, ...]: ...
    def interpolated_value(
        self, tags: str | BulkTags, time: TimeInput
    ) -> PointValue | tuple[ValueResult, ...]:
        """指定時刻の 1 件の内挿値。"""
        af_time = convert.to_af_time(time)
        return self._single_value(
            tags,
            lambda point: point.InterpolatedValue(af_time),
            lambda points: points.InterpolatedValue(af_time),
        )

    @overload
    def interpolated_values(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> PointValues: ...
    @overload
    def interpolated_values(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ValuesResult, ...]: ...
    def interpolated_values(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
    ) -> PointValues | tuple[ValuesResult, ...]:
        """期間内を一定間隔で内挿した値。"""
        time_range = convert.to_af_time_range(start, end)
        span = convert.to_af_time_span(interval)
        return self._values(
            tags,
            lambda point: point.InterpolatedValues(
                time_range, span, filter_expression, include_filtered
            ),
            lambda points, paging: points.InterpolatedValues(
                time_range, span, filter_expression, include_filtered, paging
            ),
        )

    @overload
    def interpolated_values_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        window: timedelta | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> PointColumns: ...
    @overload
    def interpolated_values_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        window: timedelta | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> tuple[ColumnsResult, ...]: ...
    def interpolated_values_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        window: timedelta | None = None,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        max_concurrency: int = 1,
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        """期間内を一定間隔で内挿した値を列指向の連続配列（PointColumns）で返す。

        window を指定すると、分割取得と境界重複除去の後に Rust の concat_point_columns で
        結合して返す。
        """
        _check_max_concurrency(max_concurrency)
        if window is None:
            time_range = convert.to_af_time_range(start, end)
            span = convert.to_af_time_span(interval)
            if (
                not isinstance(tags, str)
                and max_concurrency > 1
                and bridge.is_parallel_bridge_loaded()
            ):
                resolved = self._ensure_resolved(tags)
                results: list[ColumnsResult] = []
                if resolved._found_points:
                    af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging()
                    af_ranges = convert.to_af_time_range_list((time_range,))
                    with translate_errors():
                        parallel = bridge.iter_parallel_interpolated(
                            resolved._point_list,
                            af_ranges,
                            span,
                            filter_expression,
                            include_filtered,
                            af_page_type,
                            eff_page_size,
                            timeout_sec,
                            max_concurrency,
                        )
                        if parallel is not None:
                            with closing(parallel):
                                results = [item for _, item in parallel]
                return order_results(resolved.requested_tags, results)
            return self._columns(
                tags,
                lambda point: point.InterpolatedValues(
                    time_range, span, filter_expression, include_filtered
                ),
                lambda points, paging: points.InterpolatedValues(
                    time_range, span, filter_expression, include_filtered, paging
                ),
            )
        windows, span, descending = _prepare_interpolated_chunks(start, end, interval, window)
        if isinstance(tags, str):
            point = self._find_one(tags)
            if max_concurrency > 1 and len(windows) > 1 and bridge.is_parallel_bridge_loaded():
                af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging()
                return _collect_single_columns(
                    point.Name,
                    _iter_single_interpolated_parallel(
                        point,
                        windows,
                        span,
                        descending=descending,
                        filter_expression=filter_expression,
                        include_filtered=include_filtered,
                        af_page_type=af_page_type,
                        page_size=eff_page_size,
                        timeout_seconds=timeout_sec,
                        max_concurrency=max_concurrency,
                    ),
                )
            return _collect_single_columns(
                point.Name,
                _iter_single_interpolated_chunked(
                    point,
                    windows,
                    span,
                    descending=descending,
                    filter_expression=filter_expression,
                    include_filtered=include_filtered,
                ),
            )
        resolved = self._ensure_resolved(tags)
        if max_concurrency > 1 and bridge.is_parallel_bridge_loaded():
            af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging()
            return _collect_bulk_columns(
                resolved,
                _iter_bulk_interpolated_parallel(
                    resolved,
                    windows,
                    span,
                    descending=descending,
                    filter_expression=filter_expression,
                    include_filtered=include_filtered,
                    af_page_type=af_page_type,
                    page_size=eff_page_size,
                    timeout_seconds=timeout_sec,
                    max_concurrency=max_concurrency,
                ),
            )
        return _collect_bulk_columns(
            resolved,
            _iter_bulk_interpolated_chunked(
                resolved,
                windows,
                span,
                descending=descending,
                filter_expression=filter_expression,
                include_filtered=include_filtered,
                make_paging=self._make_paging_config,
            ),
        )

    @overload
    def iter_interpolated_values_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        window: timedelta | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[PointColumns]: ...
    @overload
    def iter_interpolated_values_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        window: timedelta | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[ColumnsResult]: ...
    def iter_interpolated_values_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        window: timedelta | None = None,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> Iterator[PointColumns] | Iterator[ColumnsResult]:
        """期間内の内挿値を列指向チャンク（PointColumns）として遅延ストリーミングで返す。"""
        _check_max_concurrency(max_concurrency)
        initial_paging = self._make_paging_config(
            page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
        )
        if window is None:
            if isinstance(interval, timedelta) and interval == timedelta(0):
                raise InvalidArgumentError("interval must not be zero")
            time_range = convert.to_af_time_range(start, end)
            span = convert.to_af_time_span(interval)
            if isinstance(tags, str):
                point = self._find_one(tags)
                return _iter_single_columns(
                    point.Name,
                    lambda: point.InterpolatedValues(
                        time_range, span, filter_expression, include_filtered
                    ),
                )
            resolved = self._ensure_resolved(tags)
            if not resolved._found_points:
                return iter(resolved._missing_errors)
            if max_concurrency > 1 and bridge.is_parallel_bridge_loaded():
                af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging(
                    page_type=page_type,
                    page_size=page_size,
                    operation_timeout=operation_timeout,
                )
                af_ranges = convert.to_af_time_range_list((time_range,))
                return _iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_interpolated(
                        resolved._point_list,
                        af_ranges,
                        span,
                        filter_expression,
                        include_filtered,
                        af_page_type,
                        eff_page_size,
                        timeout_sec,
                        max_concurrency,
                    ),
                    resolved._missing_errors,
                )
            with translate_errors(initial_paging):
                stream = resolved._point_list.InterpolatedValues(
                    time_range, span, filter_expression, include_filtered, initial_paging
                )
            return _iter_bulk_columns(stream, initial_paging, resolved._missing_errors)

        windows, span, descending = _prepare_interpolated_chunks(start, end, interval, window)
        if isinstance(tags, str):
            point = self._find_one(tags)
            if max_concurrency > 1 and len(windows) > 1 and bridge.is_parallel_bridge_loaded():
                af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging(
                    page_type=page_type,
                    page_size=page_size,
                    operation_timeout=operation_timeout,
                )
                return _iter_single_interpolated_parallel(
                    point,
                    windows,
                    span,
                    descending=descending,
                    filter_expression=filter_expression,
                    include_filtered=include_filtered,
                    af_page_type=af_page_type,
                    page_size=eff_page_size,
                    timeout_seconds=timeout_sec,
                    max_concurrency=max_concurrency,
                )
            return _iter_single_interpolated_chunked(
                point,
                windows,
                span,
                descending=descending,
                filter_expression=filter_expression,
                include_filtered=include_filtered,
            )
        resolved = self._ensure_resolved(tags)
        if max_concurrency > 1 and bridge.is_parallel_bridge_loaded():
            af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
            )
            return _iter_bulk_interpolated_parallel(
                resolved,
                windows,
                span,
                descending=descending,
                filter_expression=filter_expression,
                include_filtered=include_filtered,
                af_page_type=af_page_type,
                page_size=eff_page_size,
                timeout_seconds=timeout_sec,
                max_concurrency=max_concurrency,
            )
        return _iter_bulk_interpolated_chunked(
            resolved,
            windows,
            span,
            descending=descending,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            make_paging=lambda: self._make_paging_config(
                page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
            ),
        )

    @overload
    def interpolated_values_by_count(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> PointValues: ...
    @overload
    def interpolated_values_by_count(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ValuesResult, ...]: ...
    def interpolated_values_by_count(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
    ) -> PointValues | tuple[ValuesResult, ...]:
        """期間内を等間隔に指定件数で内挿した値。"""
        check_positive("count", count)
        time_range = convert.to_af_time_range(start, end)
        return self._values(
            tags,
            lambda point: point.InterpolatedValuesByCount(
                time_range, count, filter_expression, include_filtered
            ),
            lambda points, paging: points.InterpolatedValuesByCount(
                time_range, count, filter_expression, include_filtered, paging
            ),
        )

    @overload
    def interpolated_values_by_count_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> PointColumns: ...
    @overload
    def interpolated_values_by_count_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> tuple[ColumnsResult, ...]: ...
    def interpolated_values_by_count_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        max_concurrency: int = 1,
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        """期間内を等間隔に指定件数で内挿した値を列指向の連続配列（PointColumns）で返す。

        時間の分割は提供しない（docs/large-data-retrieval-design.md の R15）。
        """
        retrieval = self._interpolated_by_count_retrieval(
            start,
            end,
            count,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_INTERPOLATED_BY_COUNT,
            ),
        )
        return self._collect_columns(tags, retrieval)

    @overload
    def iter_interpolated_values_by_count_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[PointColumns]: ...
    @overload
    def iter_interpolated_values_by_count_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[ColumnsResult]: ...
    def iter_interpolated_values_by_count_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> Iterator[PointColumns] | Iterator[ColumnsResult]:
        """件数指定の内挿値を列指向チャンク（PointColumns）として遅延ストリーミングで返す。"""
        retrieval = self._interpolated_by_count_retrieval(
            start,
            end,
            count,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_INTERPOLATED_BY_COUNT,
            ),
        )
        return self._iterate(tags, retrieval)

    @overload
    def interpolated_values_at_times(
        self,
        tags: str,
        times: Sequence[TimeInput],
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> PointValues: ...
    @overload
    def interpolated_values_at_times(
        self,
        tags: BulkTags,
        times: Sequence[TimeInput],
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ValuesResult, ...]: ...
    def interpolated_values_at_times(
        self,
        tags: str | BulkTags,
        times: Sequence[TimeInput],
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
    ) -> PointValues | tuple[ValuesResult, ...]:
        """指定した各時刻の内挿値。"""
        af_times = convert.to_af_time_list(times)
        return self._values(
            tags,
            lambda point: point.InterpolatedValuesAtTimes(
                af_times, filter_expression, include_filtered
            ),
            lambda points, paging: points.InterpolatedValuesAtTimes(
                af_times, filter_expression, include_filtered, paging
            ),
        )

    @overload
    def interpolated_values_at_times_columns(
        self,
        tags: str,
        times: Sequence[TimeInput],
        *,
        chunk_size: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> PointColumns: ...
    @overload
    def interpolated_values_at_times_columns(
        self,
        tags: BulkTags,
        times: Sequence[TimeInput],
        *,
        chunk_size: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        max_concurrency: int = ...,
    ) -> tuple[ColumnsResult, ...]: ...
    def interpolated_values_at_times_columns(
        self,
        tags: str | BulkTags,
        times: Sequence[TimeInput],
        *,
        chunk_size: int | None = None,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        max_concurrency: int = 1,
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        """指定した各時刻の内挿値を列指向の連続配列（PointColumns）で返す。

        chunk_size を指定すると時刻の列を chunk_size 件ずつに分けて要求し、Rust の
        concat_point_columns で結合する。
        """
        retrieval = self._at_times_retrieval(
            times,
            chunk_size=chunk_size,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_INTERPOLATED_AT_TIMES,
            ),
        )
        return self._collect_columns(tags, retrieval)

    @overload
    def iter_interpolated_values_at_times_columns(
        self,
        tags: str,
        times: Sequence[TimeInput],
        *,
        chunk_size: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[PointColumns]: ...
    @overload
    def iter_interpolated_values_at_times_columns(
        self,
        tags: BulkTags,
        times: Sequence[TimeInput],
        *,
        chunk_size: int | None = ...,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[ColumnsResult]: ...
    def iter_interpolated_values_at_times_columns(
        self,
        tags: str | BulkTags,
        times: Sequence[TimeInput],
        *,
        chunk_size: int | None = None,
        filter_expression: str | None = None,
        include_filtered: bool = False,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> Iterator[PointColumns] | Iterator[ColumnsResult]:
        """指定時刻の内挿値を列指向チャンク（PointColumns）として遅延ストリーミングで返す。"""
        retrieval = self._at_times_retrieval(
            times,
            chunk_size=chunk_size,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_INTERPOLATED_AT_TIMES,
            ),
        )
        return self._iterate(tags, retrieval)

    @overload
    def plot_values(
        self, tags: str, start: TimeInput, end: TimeInput, intervals: int
    ) -> PointValues: ...
    @overload
    def plot_values(
        self, tags: BulkTags, start: TimeInput, end: TimeInput, intervals: int
    ) -> tuple[ValuesResult, ...]: ...
    def plot_values(
        self, tags: str | BulkTags, start: TimeInput, end: TimeInput, intervals: int
    ) -> PointValues | tuple[ValuesResult, ...]:
        """描画向けに区間ごとの代表点（各区間最大 5 点）を取得する。"""
        check_positive("intervals", intervals)
        time_range = convert.to_af_time_range(start, end)
        return self._values(
            tags,
            lambda point: point.PlotValues(time_range, intervals),
            lambda points, paging: points.PlotValues(time_range, intervals, paging),
        )

    @overload
    def plot_values_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        intervals: int,
        *,
        max_concurrency: int = ...,
    ) -> PointColumns: ...
    @overload
    def plot_values_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        intervals: int,
        *,
        max_concurrency: int = ...,
    ) -> tuple[ColumnsResult, ...]: ...
    def plot_values_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        intervals: int,
        *,
        max_concurrency: int = 1,
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        """描画向けの代表点（各区間最大 5 点）を列指向の連続配列（PointColumns）で返す。"""
        _check_max_concurrency(max_concurrency)
        check_positive("intervals", intervals)
        time_range = convert.to_af_time_range(start, end)
        if not isinstance(tags, str) and max_concurrency > 1 and bridge.is_parallel_bridge_loaded():
            resolved = self._ensure_resolved(tags)
            results: list[ColumnsResult] = []
            if resolved._found_points:
                af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging()
                af_ranges = convert.to_af_time_range_list((time_range,))
                with translate_errors():
                    parallel = bridge.iter_parallel_plot(
                        resolved._point_list,
                        af_ranges,
                        intervals,
                        af_page_type,
                        eff_page_size,
                        timeout_sec,
                        max_concurrency,
                    )
                    if parallel is not None:
                        with closing(parallel):
                            results = [item for _, item in parallel]
            return order_results(resolved.requested_tags, results)
        return self._columns(
            tags,
            lambda point: point.PlotValues(time_range, intervals),
            lambda points, paging: points.PlotValues(time_range, intervals, paging),
        )

    @overload
    def iter_plot_values_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        intervals: int,
        *,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[PointColumns]: ...
    @overload
    def iter_plot_values_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        intervals: int,
        *,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[ColumnsResult]: ...
    def iter_plot_values_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        intervals: int,
        *,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> Iterator[PointColumns] | Iterator[ColumnsResult]:
        """描画向けの代表点（PointColumns）を遅延ストリーミングで返す。"""
        _check_max_concurrency(max_concurrency)
        initial_paging = self._make_paging_config(
            page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
        )
        check_positive("intervals", intervals)
        time_range = convert.to_af_time_range(start, end)
        if isinstance(tags, str):
            point = self._find_one(tags)
            return _iter_single_columns(point.Name, lambda: point.PlotValues(time_range, intervals))
        resolved = self._ensure_resolved(tags)
        if not resolved._found_points:
            return iter(resolved._missing_errors)
        if max_concurrency > 1 and bridge.is_parallel_bridge_loaded():
            af_page_type, eff_page_size, timeout_sec = self._resolve_parallel_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
            )
            af_ranges = convert.to_af_time_range_list((time_range,))
            return _iter_parallel_non_windowed(
                lambda: bridge.iter_parallel_plot(
                    resolved._point_list,
                    af_ranges,
                    intervals,
                    af_page_type,
                    eff_page_size,
                    timeout_sec,
                    max_concurrency,
                ),
                resolved._missing_errors,
            )
        with translate_errors(initial_paging):
            stream = resolved._point_list.PlotValues(time_range, intervals, initial_paging)
        return _iter_bulk_columns(stream, initial_paging, resolved._missing_errors)

    @overload
    def summaries(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
    ) -> PointSummaries: ...
    @overload
    def summaries(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
    ) -> tuple[SummariesResult, ...]: ...
    def summaries(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = CalculationBasis.TIME_WEIGHTED,
        timestamp: TimestampCalculation = TimestampCalculation.AUTO,
    ) -> PointSummaries | tuple[SummariesResult, ...]:
        """一定間隔の区間ごとのサマリー。"""
        time_range = convert.to_af_time_range(start, end)
        span = convert.to_af_time_span(duration)
        af_types = convert.to_af_summary_types(summary_types)
        af_basis = convert.to_af_calculation_basis(basis)
        af_timestamp = convert.to_af_timestamp_calculation(timestamp)
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                result = point.Summaries(time_range, span, af_types, af_basis, af_timestamp)
                return _to_summaries(point.Name, result)
        resolved = self._ensure_resolved(tags)
        results: list[SummariesResult] = []
        if resolved._found_points:
            paging = self._make_paging_config()
            with translate_errors(paging):
                bulk = resolved._point_list.Summaries(
                    time_range, span, af_types, af_basis, af_timestamp, paging
                )
                results = [_bulk_summaries(result) for result in bulk]
        return order_results(resolved.requested_tags, results)

    @overload
    def summaries_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
        *,
        window: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> PointSummaryColumns: ...
    @overload
    def summaries_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
        *,
        window: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> tuple[SummaryColumnsResult, ...]: ...
    def summaries_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = CalculationBasis.TIME_WEIGHTED,
        timestamp: TimestampCalculation = TimestampCalculation.AUTO,
        *,
        window: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> PointSummaryColumns | tuple[SummaryColumnsResult, ...]:
        """一定間隔の区間ごとのサマリーを列指向（PointSummaryColumns）で返す。

        window を指定すると時間窓ごとに取得し、Rust の concat_point_summary_columns で結合する
        （区間は重ならないため、重複除去はしない）。
        """
        retrieval = self._summaries_retrieval(
            start,
            end,
            duration,
            summary_types,
            basis,
            timestamp,
            window=window,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency, parallel_method=bridge.PARALLEL_SUMMARIES
            ),
        )
        return self._collect_summaries(tags, retrieval)

    @overload
    def iter_summaries_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
        *,
        window: timedelta | None = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[PointSummaryColumns]: ...
    @overload
    def iter_summaries_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
        *,
        window: timedelta | None = ...,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[SummaryColumnsResult]: ...
    def iter_summaries_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = CalculationBasis.TIME_WEIGHTED,
        timestamp: TimestampCalculation = TimestampCalculation.AUTO,
        *,
        window: timedelta | None = None,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> Iterator[PointSummaryColumns] | Iterator[SummaryColumnsResult]:
        """区間ごとのサマリーを列指向チャンク（PointSummaryColumns）として遅延ストリーミングで返す。"""
        retrieval = self._summaries_retrieval(
            start,
            end,
            duration,
            summary_types,
            basis,
            timestamp,
            window=window,
            paging=self._bulk_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_SUMMARIES,
            ),
        )
        return self._iterate(tags, retrieval)

    @overload
    def summary(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
    ) -> PointSummaries: ...
    @overload
    def summary(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
    ) -> tuple[SummariesResult, ...]: ...
    def summary(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = CalculationBasis.TIME_WEIGHTED,
        timestamp: TimestampCalculation = TimestampCalculation.AUTO,
    ) -> PointSummaries | tuple[SummariesResult, ...]:
        """期間全体のサマリー。各種別の値は 1 件の列。"""
        time_range = convert.to_af_time_range(start, end)
        af_types = convert.to_af_summary_types(summary_types)
        af_basis = convert.to_af_calculation_basis(basis)
        af_timestamp = convert.to_af_timestamp_calculation(timestamp)
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                result = point.Summary(time_range, af_types, af_basis, af_timestamp)
                return _to_summary(point.Name, result)
        resolved = self._ensure_resolved(tags)
        results: list[SummariesResult] = []
        if resolved._found_points:
            paging = self._make_paging_config()
            with translate_errors(paging):
                bulk = resolved._point_list.Summary(
                    time_range, af_types, af_basis, af_timestamp, paging
                )
                results = [_bulk_summary(result) for result in bulk]
        return order_results(resolved.requested_tags, results)

    @overload
    def summary_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
        *,
        max_concurrency: int = ...,
    ) -> PointSummaryColumns: ...
    @overload
    def summary_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
        *,
        max_concurrency: int = ...,
    ) -> tuple[SummaryColumnsResult, ...]: ...
    def summary_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = CalculationBasis.TIME_WEIGHTED,
        timestamp: TimestampCalculation = TimestampCalculation.AUTO,
        *,
        max_concurrency: int = 1,
    ) -> PointSummaryColumns | tuple[SummaryColumnsResult, ...]:
        """期間全体のサマリーを列指向（PointSummaryColumns。各種別の列は 1 件）で返す。"""
        retrieval = self._summary_retrieval(
            start,
            end,
            summary_types,
            basis,
            timestamp,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency, parallel_method=bridge.PARALLEL_SUMMARY
            ),
        )
        return self._collect_summaries(tags, retrieval)

    @overload
    def iter_summary_columns(
        self,
        tags: str,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
        *,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[PointSummaryColumns]: ...
    @overload
    def iter_summary_columns(
        self,
        tags: BulkTags,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
        *,
        page_type: PageType | None = ...,
        page_size: int | None = ...,
        operation_timeout: timedelta | None = ...,
        max_concurrency: int = ...,
    ) -> Iterator[SummaryColumnsResult]: ...
    def iter_summary_columns(
        self,
        tags: str | BulkTags,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = CalculationBasis.TIME_WEIGHTED,
        timestamp: TimestampCalculation = TimestampCalculation.AUTO,
        *,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int = 1,
    ) -> Iterator[PointSummaryColumns] | Iterator[SummaryColumnsResult]:
        """期間全体のサマリー（PointSummaryColumns）を遅延ストリーミングで返す。"""
        retrieval = self._summary_retrieval(
            start,
            end,
            summary_types,
            basis,
            timestamp,
            paging=self._bulk_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_SUMMARY,
            ),
        )
        return self._iterate(tags, retrieval)

    def _make_paging_config(
        self,
        *,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
    ) -> PIPagingConfiguration:
        return _build_paging_config(
            self._page_size if page_size is None else page_size,
            self._page_type if page_type is None else page_type,
            self._operation_timeout if operation_timeout is None else operation_timeout,
        )

    def _resolve_parallel_paging(
        self,
        *,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
    ) -> tuple[PIPageType, int, float]:
        eff_page_size = self._page_size if page_size is None else page_size
        eff_page_type = self._page_type if page_type is None else page_type
        eff_timeout = self._operation_timeout if operation_timeout is None else operation_timeout
        check_positive("page_size", eff_page_size)
        af_page_type = convert.to_af_page_type(eff_page_type)
        timeout_seconds = 0.0
        if eff_timeout is not None:
            timeout_span = convert.to_net_time_span(eff_timeout)
            if timeout_span.TotalSeconds <= 0.0:
                raise InvalidArgumentError("operation_timeout must be greater than zero")
            timeout_seconds = timeout_span.TotalSeconds
        return af_page_type, eff_page_size, timeout_seconds

    def _ensure_resolved(self, tags: BulkTags) -> ResolvedPoints:
        if isinstance(tags, ResolvedPoints):
            if tags._server is not self._server and tags._server_key != self._server_key:
                raise InvalidArgumentError(
                    f"ResolvedPoints belongs to server {tags.server_name!r}, "
                    f"not {self.server_name!r}"
                )
            return tags
        return self.resolve_points(tags)

    def _find_one(self, tag: str) -> PIPoint:
        found = self._find_many([tag])
        if not found:
            raise PointNotFoundError(tag)
        return found[0]

    def _find_many(self, tags: Iterable[str]) -> list[PIPoint]:
        with translate_errors():
            return list(PIPoint.FindPIPoints(self._server, convert.to_string_list(tags), None))

    def _single_value(
        self,
        tags: str | BulkTags,
        single: Callable[[PIPoint], AFValue],
        bulk: Callable[[PIPointList], AFListResults[PIPoint, AFValue]],
    ) -> PointValue | tuple[ValueResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                return PointValue(point.Name, convert.to_pi_value(single(point)))
        resolved = self._ensure_resolved(tags)
        results: list[ValueResult] = []
        if resolved._found_points:
            with translate_errors():
                list_results = bulk(resolved._point_list)
                results = [_bulk_value(value) for value in list_results.Results]
        return order_results(resolved.requested_tags, results)

    def _values(
        self,
        tags: str | BulkTags,
        single: Callable[[PIPoint], AFValues],
        bulk: Callable[[PIPointList, PIPagingConfiguration], Iterable[AFValues]],
    ) -> PointValues | tuple[ValuesResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                values = single(point)
                return convert.to_point_values(point.Name, values)
        resolved = self._ensure_resolved(tags)
        results: list[ValuesResult] = []
        if resolved._found_points:
            paging = self._make_paging_config()
            with translate_errors(paging):
                results = [_bulk_values(values) for values in bulk(resolved._point_list, paging)]
        return order_results(resolved.requested_tags, results)

    def _columns(
        self,
        tags: str | BulkTags,
        single: Callable[[PIPoint], AFValues],
        bulk: Callable[[PIPointList, PIPagingConfiguration], Iterable[AFValues]],
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                values = single(point)
                return convert.to_point_columns(point.Name, values)
        resolved = self._ensure_resolved(tags)
        results: list[ColumnsResult] = []
        if resolved._found_points:
            paging = self._make_paging_config()
            with translate_errors(paging):
                stream = bulk(resolved._point_list, paging)
            results = list(_iter_stream_columns(stream, paging))
        return order_results(resolved.requested_tags, results)

    def _bulk_paging(
        self,
        *,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int,
        parallel_method: str,
    ) -> _BulkPaging:
        """並列度とページング設定を呼び出し時に検証し、一括取得のページング方法を決める。

        max_concurrency が 2 以上で、C# ブリッジに parallel_method の並列取得があれば並列取得を使う
        （旧版の DLL でメソッドがなければ直列の経路にフォールバックする）。
        """
        _check_max_concurrency(max_concurrency)
        self._make_paging_config(
            page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
        )
        parallel: tuple[PIPageType, int, float] | None = None
        if max_concurrency > 1 and bridge.supports_parallel(parallel_method):
            parallel = self._resolve_parallel_paging(
                page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
            )
        return _BulkPaging(
            make_config=lambda: self._make_paging_config(
                page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
            ),
            parallel=parallel,
            max_concurrency=max_concurrency,
        )

    def _iterate[T](
        self, tags: str | BulkTags, retrieval: _Retrieval[T]
    ) -> Iterator[T] | Iterator[T | PointError]:
        if isinstance(tags, str):
            return retrieval.single(self._find_one(tags))
        return _run_bulk(retrieval, self._ensure_resolved(tags))

    def _collect_columns(
        self, tags: str | BulkTags, retrieval: _Retrieval[PointColumns]
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            return _collect_single_columns(point.Name, retrieval.single(point))
        resolved = self._ensure_resolved(tags)
        return _collect_bulk_columns(resolved, _run_bulk(retrieval, resolved))

    def _collect_summaries(
        self, tags: str | BulkTags, retrieval: _Retrieval[PointSummaryColumns]
    ) -> PointSummaryColumns | tuple[SummaryColumnsResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            return _collect_single_summaries(point.Name, retrieval.single(point))
        resolved = self._ensure_resolved(tags)
        return _collect_bulk(
            resolved,
            _run_bulk(retrieval, resolved),
            concat_point_summary_columns,
            lambda name: PointSummaryColumns(name, {}),
        )

    def _summaries_retrieval(
        self,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis,
        timestamp: TimestampCalculation,
        *,
        window: timedelta | None,
        paging: _BulkPaging,
    ) -> _Retrieval[PointSummaryColumns]:
        af_types = convert.to_af_summary_types(summary_types)
        af_basis = convert.to_af_calculation_basis(basis)
        af_timestamp = convert.to_af_timestamp_calculation(timestamp)
        span = convert.to_af_time_span(duration)
        if window is None:
            ranges: tuple[AFTimeRange, ...] = (convert.to_af_time_range(start, end),)
        else:
            ranges = tuple(
                convert.to_af_time_range(w_start, w_end)
                for w_start, w_end in _plan_summary_windows(start, end, duration, window, basis)
            )
        parallel = paging.parallel

        def open_parallel(
            point_list: PIPointList,
        ) -> Generator[tuple[int, SummaryColumnsResult], None, None] | None:
            assert parallel is not None
            return bridge.iter_parallel_summaries(
                point_list,
                convert.to_af_time_range_list(ranges),
                span,
                af_types,
                af_basis,
                af_timestamp,
                *parallel,
                paging.max_concurrency,
            )

        def single(point: PIPoint) -> Iterator[PointSummaryColumns]:
            if parallel is not None and len(ranges) > 1:
                return _iter_single_parallel(lambda: open_parallel(_point_list((point,))))
            name = point.Name
            return _iter_single_requests(
                ranges,
                lambda af_range: convert.to_point_summary_columns(
                    name, point.Summaries(af_range, span, af_types, af_basis, af_timestamp)
                ),
            )

        def bulk(resolved: ResolvedPoints) -> Iterator[SummaryColumnsResult]:
            if parallel is not None:
                return _iter_parallel_non_windowed(
                    lambda: open_parallel(resolved._point_list), resolved._missing_errors
                )
            return _chain_missing(
                _iter_bulk_requests(
                    resolved._point_list,
                    ranges,
                    lambda point_list, af_range, config: point_list.Summaries(
                        af_range, span, af_types, af_basis, af_timestamp, config
                    ),
                    _iter_summaries_stream,
                    paging.make_config,
                ),
                resolved._missing_errors,
            )

        return _Retrieval(single, bulk)

    def _summary_retrieval(
        self,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis,
        timestamp: TimestampCalculation,
        *,
        paging: _BulkPaging,
    ) -> _Retrieval[PointSummaryColumns]:
        time_range = convert.to_af_time_range(start, end)
        af_types = convert.to_af_summary_types(summary_types)
        af_basis = convert.to_af_calculation_basis(basis)
        af_timestamp = convert.to_af_timestamp_calculation(timestamp)
        parallel = paging.parallel

        def single(point: PIPoint) -> Iterator[PointSummaryColumns]:
            name = point.Name
            return _iter_single_requests(
                (time_range,),
                lambda af_range: convert.summary_to_point_summary_columns(
                    name, point.Summary(af_range, af_types, af_basis, af_timestamp)
                ),
            )

        def bulk(resolved: ResolvedPoints) -> Iterator[SummaryColumnsResult]:
            if parallel is not None:
                return _iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_summary(
                        resolved._point_list,
                        time_range,
                        af_types,
                        af_basis,
                        af_timestamp,
                        *parallel,
                        paging.max_concurrency,
                    ),
                    resolved._missing_errors,
                )
            return _chain_missing(
                _iter_bulk_requests(
                    resolved._point_list,
                    (time_range,),
                    lambda point_list, af_range, config: point_list.Summary(
                        af_range, af_types, af_basis, af_timestamp, config
                    ),
                    _iter_summary_stream,
                    paging.make_config,
                ),
                resolved._missing_errors,
            )

        return _Retrieval(single, bulk)

    def _recorded_by_count_retrieval(
        self,
        start: TimeInput,
        count: int,
        forward: bool,
        boundary: BoundaryType,
        *,
        chunk_max_count: int | None,
        filter_expression: str | None,
        include_filtered: bool,
        paging: _BulkPaging,
    ) -> _Retrieval[PointColumns]:
        check_positive("count", count)
        af_start = convert.to_af_time(start)
        af_boundary = convert.to_af_boundary_type(boundary)
        if chunk_max_count is not None:
            check_positive("chunk_max_count", chunk_max_count)
            if boundary is not BoundaryType.INSIDE:
                raise InvalidArgumentError("chunk_max_count requires BoundaryType.INSIDE")
            if include_filtered:
                raise InvalidArgumentError(
                    "chunk_max_count cannot be combined with include_filtered=True"
                )
        first_count = count if chunk_max_count is None else min(count, chunk_max_count)
        parallel = paging.parallel

        def single(point: PIPoint) -> Iterator[PointColumns]:
            name = point.Name
            if chunk_max_count is None:
                return _iter_single_requests(
                    (af_start,),
                    lambda time: convert.to_point_columns(
                        name,
                        point.RecordedValuesByCount(
                            time, count, forward, af_boundary, filter_expression, include_filtered
                        ),
                    ),
                )
            return _iter_by_count_pages(
                point,
                name,
                af_start,
                None,
                count,
                forward=forward,
                af_boundary=af_boundary,
                chunk_max_count=chunk_max_count,
                filter_expression=filter_expression,
            )

        def bulk(resolved: ResolvedPoints) -> Iterator[ColumnsResult]:
            first_pages: Iterator[ColumnsResult]
            if parallel is not None:
                first_pages = _iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_recorded_by_count(
                        resolved._point_list,
                        af_start,
                        first_count,
                        forward,
                        af_boundary,
                        filter_expression,
                        include_filtered,
                        *parallel,
                        paging.max_concurrency,
                    ),
                    (),
                )
            else:
                first_pages = _iter_bulk_requests(
                    resolved._point_list,
                    (af_start,),
                    lambda point_list, time, config: point_list.RecordedValuesByCount(
                        time,
                        first_count,
                        forward,
                        af_boundary,
                        filter_expression,
                        include_filtered,
                        config,
                    ),
                    _iter_stream_columns,
                    paging.make_config,
                )
            if chunk_max_count is None:
                return _chain_missing(first_pages, resolved._missing_errors)
            return _iter_bulk_by_count_chunked(
                resolved,
                first_pages,
                count=count,
                first_count=first_count,
                forward=forward,
                af_boundary=af_boundary,
                chunk_max_count=chunk_max_count,
                filter_expression=filter_expression,
            )

        return _Retrieval(single, bulk)

    def _interpolated_by_count_retrieval(
        self,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None,
        include_filtered: bool,
        paging: _BulkPaging,
    ) -> _Retrieval[PointColumns]:
        check_positive("count", count)
        time_range = convert.to_af_time_range(start, end)
        parallel = paging.parallel

        def single(point: PIPoint) -> Iterator[PointColumns]:
            name = point.Name
            return _iter_single_requests(
                (time_range,),
                lambda af_range: convert.to_point_columns(
                    name,
                    point.InterpolatedValuesByCount(
                        af_range, count, filter_expression, include_filtered
                    ),
                ),
            )

        def bulk(resolved: ResolvedPoints) -> Iterator[ColumnsResult]:
            if parallel is not None:
                return _iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_interpolated_by_count(
                        resolved._point_list,
                        time_range,
                        count,
                        filter_expression,
                        include_filtered,
                        *parallel,
                        paging.max_concurrency,
                    ),
                    resolved._missing_errors,
                )
            return _chain_missing(
                _iter_bulk_requests(
                    resolved._point_list,
                    (time_range,),
                    lambda point_list, af_range, config: point_list.InterpolatedValuesByCount(
                        af_range, count, filter_expression, include_filtered, config
                    ),
                    _iter_stream_columns,
                    paging.make_config,
                ),
                resolved._missing_errors,
            )

        return _Retrieval(single, bulk)

    def _at_times_retrieval(
        self,
        times: Sequence[TimeInput],
        *,
        chunk_size: int | None,
        filter_expression: str | None,
        include_filtered: bool,
        paging: _BulkPaging,
    ) -> _Retrieval[PointColumns]:
        af_times = [convert.to_af_time(time) for time in times]
        chunks: tuple[List[AFTime], ...]
        if chunk_size is None:
            chunks = (convert.af_time_list(af_times),)
            times_per_chunk = len(af_times)
        else:
            check_positive("chunk_size", chunk_size)
            if include_filtered:
                raise InvalidArgumentError(
                    "chunk_size cannot be combined with include_filtered=True"
                )
            # InterpolatedValuesAtTimes は単調でない時刻の列を拒むため、分割する前に列全体を検査する
            check_monotonic_times([time.UtcSeconds for time in af_times])
            chunks = tuple(
                convert.af_time_list(af_times[index : index + chunk_size])
                for index in range(0, len(af_times), chunk_size)
            ) or (convert.af_time_list(()),)
            times_per_chunk = chunk_size
        # C# ブリッジの並列取得は空の時刻の列を受け付けないため、空なら直列で 1 回だけ呼ぶ
        parallel = paging.parallel if af_times else None

        def open_parallel(
            point_list: PIPointList,
        ) -> Generator[tuple[int, ColumnsResult], None, None] | None:
            assert parallel is not None
            return bridge.iter_parallel_interpolated_at_times(
                point_list,
                convert.af_time_list(af_times),
                times_per_chunk,
                filter_expression,
                include_filtered,
                *parallel,
                paging.max_concurrency,
            )

        def single(point: PIPoint) -> Iterator[PointColumns]:
            if parallel is not None and len(chunks) > 1:
                return _iter_single_parallel(lambda: open_parallel(_point_list((point,))))
            name = point.Name
            return _iter_single_requests(
                chunks,
                lambda chunk: convert.to_point_columns(
                    name,
                    point.InterpolatedValuesAtTimes(chunk, filter_expression, include_filtered),
                ),
            )

        def bulk(resolved: ResolvedPoints) -> Iterator[ColumnsResult]:
            if parallel is not None:
                return _iter_parallel_non_windowed(
                    lambda: open_parallel(resolved._point_list), resolved._missing_errors
                )
            return _chain_missing(
                _iter_bulk_requests(
                    resolved._point_list,
                    chunks,
                    lambda point_list, chunk, config: point_list.InterpolatedValuesAtTimes(
                        chunk, filter_expression, include_filtered, config
                    ),
                    _iter_stream_columns,
                    paging.make_config,
                ),
                resolved._missing_errors,
            )

        return _Retrieval(single, bulk)


def _prepare_recorded_chunks(
    start: TimeInput,
    end: TimeInput,
    boundary: BoundaryType,
    window: timedelta | None,
    chunk_max_count: int | None,
) -> tuple[tuple[tuple[datetime, datetime], ...], AFBoundaryType, bool]:
    """記録値チャンク分割の事前検査と時間窓計画。"""
    af_boundary = convert.to_af_boundary_type(boundary)
    if boundary is not BoundaryType.INSIDE:
        raise InvalidArgumentError("window and chunk_max_count require BoundaryType.INSIDE")
    if chunk_max_count is not None:
        check_positive("chunk_max_count", chunk_max_count)
    start_dt, end_dt = _resolve_time_bounds(start, end)
    windows = (
        plan_time_windows(start_dt, end_dt, window) if window is not None else ((start_dt, end_dt),)
    )
    return windows, af_boundary, start_dt > end_dt


def _prepare_interpolated_chunks(
    start: TimeInput,
    end: TimeInput,
    interval: IntervalInput,
    window: timedelta,
) -> tuple[tuple[tuple[datetime, datetime], ...], AFTimeSpan, bool]:
    """内挿値時間窓分割の事前検査・グリッド整合確認・時間窓計画。"""
    if isinstance(interval, str):
        raise InvalidArgumentError("window requires interval to be a timedelta for grid alignment")
    span = convert.to_af_time_span(interval)
    if interval == timedelta(0):
        raise InvalidArgumentError("interval must not be zero")
    start_dt, end_dt = _resolve_time_bounds(start, end)
    windows = plan_time_windows(start_dt, end_dt, window)
    step = interval if interval > timedelta(0) else -interval
    if interval > timedelta(0) and start_dt > end_dt:
        raise InvalidArgumentError("window with positive timedelta interval requires start <= end")
    if interval < timedelta(0) and start_dt < end_dt:
        raise InvalidArgumentError("window with negative timedelta interval requires start >= end")
    if window % step != timedelta(0):
        raise InvalidArgumentError("window must be an exact multiple of interval")
    return windows, span, start_dt > end_dt


def _plan_summary_windows(
    start: TimeInput,
    end: TimeInput,
    duration: IntervalInput,
    window: timedelta,
    basis: CalculationBasis,
) -> tuple[tuple[datetime, datetime], ...]:
    """サマリーの時間窓分割の事前検査と時間窓計画（条件の検査は Rust の check_summary_window）。"""
    if isinstance(duration, str):
        raise InvalidArgumentError(
            "window requires duration to be a timedelta for interval alignment"
        )
    start_dt, end_dt = _resolve_time_bounds(start, end)
    min_last = check_summary_window(start_dt, end_dt, duration, window, basis)
    return plan_time_windows(start_dt, end_dt, window, min_last_window=min_last)


def _run_bulk[T](retrieval: _Retrieval[T], resolved: ResolvedPoints) -> Iterator[T | PointError]:
    """見つかった PI Point がなければ一括呼び出しをせず、欠損タグのエラーだけを返す。"""
    if not resolved._found_points:
        return iter(resolved._missing_errors)
    return retrieval.bulk(resolved)


def _chain_missing[T](
    results: Iterator[T], missing_errors: tuple[PointError, ...]
) -> Iterator[T | PointError]:
    yield from results
    yield from missing_errors


def _iter_single_requests[P, T](params: Iterable[P], request: Callable[[P], T]) -> Iterator[T]:
    """単一タグの要求を順に呼び、変換した結果を返す（.NET の例外はドメイン例外にする）。"""
    for param in params:
        with translate_errors():
            result = request(param)
        yield result


def _iter_single_parallel[T](
    open_parallel: Callable[[], Generator[tuple[int, T | PointError], None, None] | None],
) -> Iterator[T]:
    """単一タグの並列ストリームを遅延起動して結果を返す。エラーは PointDataError にする。"""
    with translate_errors():
        stream = open_parallel()
        if stream is None:
            return
        with closing(stream):
            for _, item in stream:
                if isinstance(item, PointError):
                    raise PointDataError(item.message)
                yield item


def _iter_bulk_requests[P, S, T](
    point_list: PIPointList,
    params: Iterable[P],
    request: Callable[[PIPointList, P, PIPagingConfiguration], S],
    convert_stream: Callable[[S, PIPagingConfiguration], Iterator[T]],
    make_paging: Callable[[], PIPagingConfiguration],
) -> Iterator[T]:
    """要求ごとに新しい PIPagingConfiguration で一括呼び出しを行い、結果を変換して順に返す。"""
    for param in params:
        paging = make_paging()
        with translate_errors(paging):
            stream = request(point_list, param, paging)
        yield from convert_stream(stream, paging)


def _iter_by_count_pages(
    point: PIPoint,
    point_name: str,
    cursor: AFTime,
    boundary: CursorBoundary | None,
    remaining: int,
    *,
    forward: bool,
    af_boundary: AFBoundaryType,
    chunk_max_count: int,
    filter_expression: str | None,
) -> Iterator[PointColumns]:
    """RecordedValuesByCount を chunk_max_count 件以下の要求に分け、合計 remaining 件まで返す。

    2 回目以降は前回末尾のタイムスタンプから要求し、そのタイムスタンプで出力済みの件数を
    advance_chunk_cursor で除く。要求の件数は残りの件数と出力済みの件数の和を超えないようにし、
    その要求で残りがそろう場合は継続の判定（同じタイムスタンプの連続による停止の検出）をしない。
    """
    while remaining > 0:
        already = 0 if boundary is None else boundary.count_at_timestamp
        request_count = min(chunk_max_count, remaining + already)
        final = request_count == remaining + already
        with translate_errors():
            values = point.RecordedValuesByCount(
                cursor, request_count, forward, af_boundary, filter_expression, False
            )
            columns = convert.to_point_columns(point_name, values)
        step = advance_chunk_cursor(
            columns.timestamps_us,
            boundary,
            descending=not forward,
            max_count=None if final else request_count,
        )
        stop = min(len(columns), step.skip_count + remaining)
        page = slice_point_columns(columns, step.skip_count, stop)
        if len(page) > 0:
            yield page
        remaining -= len(page)
        if final or not step.has_more or step.next_boundary is None:
            return
        boundary = step.next_boundary
        cursor = convert.to_af_time(_datetime_from_us(boundary.timestamp_us))


def _iter_bulk_by_count_chunked(
    resolved: ResolvedPoints,
    first_pages: Iterator[ColumnsResult],
    *,
    count: int,
    first_count: int,
    forward: bool,
    af_boundary: AFBoundaryType,
    chunk_max_count: int,
    filter_expression: str | None,
) -> Iterator[ColumnsResult]:
    """一括の最初のページを返し、件数が残るタグだけ事前解決済みの PIPoint で続きを取得する。"""
    final = first_count == count
    overflow: list[tuple[str, CursorBoundary, int]] = []
    for result in first_pages:
        if isinstance(result, PointError):
            yield result
            continue
        step = advance_chunk_cursor(
            result.timestamps_us,
            None,
            descending=not forward,
            max_count=None if final else first_count,
        )
        if len(result) > 0:
            yield result
        if step.has_more and step.next_boundary is not None:
            overflow.append((result.point_name, step.next_boundary, count - len(result)))
    for name, boundary, remaining in overflow:
        point = resolved._point_by_key[_ascii_lower(name)]
        try:
            yield from _iter_by_count_pages(
                point,
                name,
                convert.to_af_time(_datetime_from_us(boundary.timestamp_us)),
                boundary,
                remaining,
                forward=forward,
                af_boundary=af_boundary,
                chunk_max_count=chunk_max_count,
                filter_expression=filter_expression,
            )
        except PointDataError as error:
            yield PointError(name, PointErrorKind.DATA_ERROR, str(error))
    yield from resolved._missing_errors


def _iter_single_columns(point_name: str, fetch: Callable[[], AFValues]) -> Iterator[PointColumns]:
    with translate_errors():
        values = fetch()
        yield convert.to_point_columns(point_name, values)


def _iter_stream_columns(
    stream: Iterable[AFValues],
    paging: PIPagingConfiguration,
) -> Iterator[ColumnsResult]:
    """AFValues ストリームを CSR バッチブリッジ優先で列指向結果へ変換する。"""
    with translate_errors(paging):
        batched = bridge.iter_batch_stream_results(stream)
        if batched is not None:
            with closing(batched):
                yield from batched
            return
        for values in stream:
            yield _bulk_columns(values)


def _iter_bulk_columns(
    stream: Iterable[AFValues],
    paging: PIPagingConfiguration,
    missing_errors: tuple[PointError, ...],
) -> Iterator[ColumnsResult]:
    yield from _iter_stream_columns(stream, paging)
    yield from missing_errors


def _iter_summaries_stream(
    stream: Iterable[Dictionary[AFSummaryTypes, AFValues]],
    paging: PIPagingConfiguration,
) -> Iterator[SummaryColumnsResult]:
    """PIPointList.Summaries の結果を CSR バッチブリッジ優先で列指向の結果へ変換する。"""
    with translate_errors(paging):
        batched = bridge.iter_summaries_batch_stream_results(stream)
        if batched is not None:
            with closing(batched):
                yield from batched
            return
        for result in stream:
            yield _bulk_summaries_columns(result)


def _iter_summary_stream(
    stream: Iterable[Dictionary[AFSummaryTypes, AFValue]],
    paging: PIPagingConfiguration,
) -> Iterator[SummaryColumnsResult]:
    """PIPointList.Summary の結果を CSR バッチブリッジ優先で列指向の結果へ変換する。"""
    with translate_errors(paging):
        batched = bridge.iter_summary_batch_stream_results(stream)
        if batched is not None:
            with closing(batched):
                yield from batched
            return
        for result in stream:
            yield _bulk_summary_columns(result)


def _iter_parallel_non_windowed[T](
    open_parallel: Callable[[], Generator[tuple[int, T], None, None] | None],
    missing_errors: tuple[PointError, ...],
) -> Iterator[T | PointError]:
    """単一時間範囲の並列ストリームを遅延起動・消費し、末尾に欠損タグエラーを返す。"""
    with translate_errors():
        stream = open_parallel()
        if stream is not None:
            with closing(stream):
                for _, item in stream:
                    yield item
    yield from missing_errors


def _fetch_point_cursor_page(
    point: PIPoint,
    point_name: str,
    cursor_start: datetime,
    w_end: datetime,
    w_end_us: int,
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    req_max_count: int,
    filter_expression: str | None,
    include_filtered: bool,
) -> PointColumns:
    """単一 PIPoint から 1 チャンク分を取得する。

    降順かつ cursor_start == w_end の最終終端では AFTimeRange(T, T) が昇順扱いになるため、
    RecordedValuesByCount(forward=False) で降順を維持して w_end より前の要素を切り落とす。
    """
    if descending and cursor_start == w_end and req_max_count > 0:
        af_start = convert.to_af_time(cursor_start)
        with translate_errors():
            values = point.RecordedValuesByCount(
                af_start,
                req_max_count,
                False,
                af_boundary,
                filter_expression,
                include_filtered,
            )
            columns = convert.to_point_columns(point_name, values)
        return _trim_descending_past_end(columns, w_end_us)
    af_range = convert.to_af_time_range(cursor_start, w_end)
    with translate_errors():
        values = point.RecordedValues(
            af_range, af_boundary, filter_expression, include_filtered, req_max_count
        )
        return convert.to_point_columns(point_name, values)


def _iter_single_recorded_chunked(
    point: PIPoint,
    windows: tuple[tuple[datetime, datetime], ...],
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    chunk_max_count: int | None,
    filter_expression: str | None,
    include_filtered: bool,
) -> Iterator[PointColumns]:
    boundary_state: CursorBoundary | None = None
    req_max_count = 0 if chunk_max_count is None else chunk_max_count
    last_index = len(windows) - 1
    for w_index, (w_start, w_end) in enumerate(windows):
        has_next_window = w_index < last_index
        w_end_us = _datetime_to_us(w_end)
        cursor_start = w_start
        while True:
            columns = _fetch_point_cursor_page(
                point,
                point.Name,
                cursor_start,
                w_end,
                w_end_us,
                af_boundary,
                descending=descending,
                req_max_count=req_max_count,
                filter_expression=filter_expression,
                include_filtered=include_filtered,
            )
            step = advance_chunk_cursor(
                columns.timestamps_us,
                boundary_state,
                descending=descending,
                max_count=chunk_max_count,
            )
            boundary_state = step.next_boundary
            trimmed = slice_point_columns(columns, step.skip_count)
            if len(trimmed) > 0:
                yield trimmed
            if not step.has_more or step.next_boundary is None:
                break
            if has_next_window and step.next_boundary.timestamp_us == w_end_us:
                # 次の時間窓が w_end から始まるため、ゼロ幅の追加 RPC を省き次窓へ引き継ぐ
                break
            cursor_start = _datetime_from_us(step.next_boundary.timestamp_us)


def _drain_point_cursor(
    point: PIPoint,
    point_name: str,
    w_end: datetime,
    w_end_us: int,
    has_next_window: bool,
    af_boundary: AFBoundaryType,
    boundaries: dict[str, CursorBoundary],
    *,
    descending: bool,
    chunk_max_count: int,
    filter_expression: str | None,
    include_filtered: bool,
) -> Iterator[ColumnsResult]:
    while True:
        prev = boundaries.get(point_name)
        if prev is None:
            return
        if has_next_window and prev.timestamp_us == w_end_us:
            return
        try:
            columns = _fetch_point_cursor_page(
                point,
                point_name,
                _datetime_from_us(prev.timestamp_us),
                w_end,
                w_end_us,
                af_boundary,
                descending=descending,
                req_max_count=chunk_max_count,
                filter_expression=filter_expression,
                include_filtered=include_filtered,
            )
        except PointDataError as error:
            yield PointError(point_name, PointErrorKind.DATA_ERROR, str(error))
            return
        step = advance_chunk_cursor(
            columns.timestamps_us,
            prev,
            descending=descending,
            max_count=chunk_max_count,
        )
        if step.next_boundary is not None:
            boundaries[point_name] = step.next_boundary
        trimmed = slice_point_columns(columns, step.skip_count)
        if len(trimmed) > 0:
            yield trimmed
        if not step.has_more:
            return


def _iter_single_recorded_parallel(
    point: PIPoint,
    windows: tuple[tuple[datetime, datetime], ...],
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    chunk_max_count: int | None,
    filter_expression: str | None,
    include_filtered: bool,
    af_page_type: PIPageType,
    page_size: int,
    timeout_seconds: float,
    max_concurrency: int,
) -> Iterator[PointColumns]:
    req_max_count = 0 if chunk_max_count is None else chunk_max_count
    last_index = len(windows) - 1
    af_ranges = convert.to_af_time_range_list(
        convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows
    )
    boundaries: dict[str, CursorBoundary] = {}
    with translate_errors():
        stream = bridge.iter_parallel_recorded(
            _point_list((point,)),
            af_ranges,
            af_boundary,
            filter_expression,
            include_filtered,
            req_max_count,
            af_page_type,
            page_size,
            timeout_seconds,
            max_concurrency,
        )
        if stream is None:
            return
        with closing(stream):
            for w_index, result in stream:
                if isinstance(result, PointError):
                    raise PointDataError(result.message)
                has_next_window = w_index < last_index
                _, w_end = windows[w_index]
                w_end_us = _datetime_to_us(w_end)
                name = result.point_name
                step = advance_chunk_cursor(
                    result.timestamps_us,
                    boundaries.get(name),
                    descending=descending,
                    max_count=chunk_max_count,
                )
                if step.next_boundary is not None:
                    boundaries[name] = step.next_boundary
                trimmed = slice_point_columns(result, step.skip_count)
                if len(trimmed) > 0:
                    yield trimmed
                if (
                    chunk_max_count is not None
                    and step.has_more
                    and not (
                        has_next_window
                        and step.next_boundary is not None
                        and step.next_boundary.timestamp_us == w_end_us
                    )
                ):
                    for item in _drain_point_cursor(
                        point,
                        name,
                        w_end,
                        w_end_us,
                        has_next_window,
                        af_boundary,
                        boundaries,
                        descending=descending,
                        chunk_max_count=chunk_max_count,
                        filter_expression=filter_expression,
                        include_filtered=include_filtered,
                    ):
                        if isinstance(item, PointError):
                            raise PointDataError(item.message)
                        yield item


def _iter_bulk_recorded_parallel(
    resolved: ResolvedPoints,
    windows: tuple[tuple[datetime, datetime], ...],
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    chunk_max_count: int | None,
    filter_expression: str | None,
    include_filtered: bool,
    af_page_type: PIPageType,
    page_size: int,
    timeout_seconds: float,
    max_concurrency: int,
) -> Iterator[ColumnsResult]:
    if resolved._found_points:
        req_max_count = 0 if chunk_max_count is None else chunk_max_count
        last_index = len(windows) - 1
        af_ranges = convert.to_af_time_range_list(
            convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows
        )
        boundaries: dict[str, CursorBoundary] = {}
        active_window: int | None = None
        overflow_names: list[str] = []

        def drain_window(w_idx: int) -> Iterator[ColumnsResult]:
            if chunk_max_count is None or not overflow_names:
                overflow_names.clear()
                return
            has_next = w_idx < last_index
            _, end_dt = windows[w_idx]
            end_us = _datetime_to_us(end_dt)
            pending = list(overflow_names)
            overflow_names.clear()
            for tag_name in pending:
                point = resolved._point_by_key[_ascii_lower(tag_name)]
                yield from _drain_point_cursor(
                    point,
                    tag_name,
                    end_dt,
                    end_us,
                    has_next,
                    af_boundary,
                    boundaries,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                    include_filtered=include_filtered,
                )

        with translate_errors():
            stream = bridge.iter_parallel_recorded(
                resolved._point_list,
                af_ranges,
                af_boundary,
                filter_expression,
                include_filtered,
                req_max_count,
                af_page_type,
                page_size,
                timeout_seconds,
                max_concurrency,
            )
            if stream is not None:
                with closing(stream):
                    for w_index, result in stream:
                        if active_window is not None and w_index != active_window:
                            yield from drain_window(active_window)
                        active_window = w_index
                        if isinstance(result, PointError):
                            yield result
                            continue
                        has_next_window = w_index < last_index
                        _, w_end = windows[w_index]
                        w_end_us = _datetime_to_us(w_end)
                        name = result.point_name
                        step = advance_chunk_cursor(
                            result.timestamps_us,
                            boundaries.get(name),
                            descending=descending,
                            max_count=chunk_max_count,
                        )
                        if step.next_boundary is not None:
                            boundaries[name] = step.next_boundary
                        trimmed = slice_point_columns(result, step.skip_count)
                        if len(trimmed) > 0:
                            yield trimmed
                        if step.has_more and not (
                            has_next_window
                            and step.next_boundary is not None
                            and step.next_boundary.timestamp_us == w_end_us
                        ):
                            overflow_names.append(name)
        if active_window is not None and overflow_names:
            yield from drain_window(active_window)
    yield from resolved._missing_errors


def _iter_bulk_recorded_chunked(
    resolved: ResolvedPoints,
    windows: tuple[tuple[datetime, datetime], ...],
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    chunk_max_count: int | None,
    filter_expression: str | None,
    include_filtered: bool,
    make_paging: Callable[[], PIPagingConfiguration],
) -> Iterator[ColumnsResult]:
    if resolved._found_points:
        boundaries: dict[str, CursorBoundary] = {}
        req_max_count = 0 if chunk_max_count is None else chunk_max_count
        last_index = len(windows) - 1
        for w_index, (w_start, w_end) in enumerate(windows):
            has_next_window = w_index < last_index
            w_end_us = _datetime_to_us(w_end)
            af_range = convert.to_af_time_range(w_start, w_end)
            paging = make_paging()
            overflow_names: list[str] = []
            with translate_errors(paging):
                stream = resolved._point_list.RecordedValues(
                    af_range,
                    af_boundary,
                    filter_expression,
                    include_filtered,
                    paging,
                    req_max_count,
                )
            for result in _iter_stream_columns(stream, paging):
                if isinstance(result, PointError):
                    yield result
                    continue
                name = result.point_name
                step = advance_chunk_cursor(
                    result.timestamps_us,
                    boundaries.get(name),
                    descending=descending,
                    max_count=chunk_max_count,
                )
                if step.next_boundary is not None:
                    boundaries[name] = step.next_boundary
                trimmed = slice_point_columns(result, step.skip_count)
                if len(trimmed) > 0:
                    yield trimmed
                if step.has_more and not (
                    has_next_window
                    and step.next_boundary is not None
                    and step.next_boundary.timestamp_us == w_end_us
                ):
                    overflow_names.append(name)
            # バルクストリームを読み切ってから、上限到達タグだけ事前解決済み PIPoint で継続取得する
            if chunk_max_count is not None:
                for name in overflow_names:
                    point = resolved._point_by_key[_ascii_lower(name)]
                    yield from _drain_point_cursor(
                        point,
                        name,
                        w_end,
                        w_end_us,
                        has_next_window,
                        af_boundary,
                        boundaries,
                        descending=descending,
                        chunk_max_count=chunk_max_count,
                        filter_expression=filter_expression,
                        include_filtered=include_filtered,
                    )
    yield from resolved._missing_errors


def _iter_single_interpolated_chunked(
    point: PIPoint,
    windows: tuple[tuple[datetime, datetime], ...],
    span: AFTimeSpan,
    *,
    descending: bool,
    filter_expression: str | None,
    include_filtered: bool,
) -> Iterator[PointColumns]:
    boundary_state: CursorBoundary | None = None
    for w_start, w_end in windows:
        af_range = convert.to_af_time_range(w_start, w_end)
        with translate_errors():
            values = point.InterpolatedValues(af_range, span, filter_expression, include_filtered)
            columns = convert.to_point_columns(point.Name, values)
        step = advance_chunk_cursor(
            columns.timestamps_us,
            boundary_state,
            descending=descending,
            max_count=None,
        )
        boundary_state = step.next_boundary
        trimmed = slice_point_columns(columns, step.skip_count)
        if len(trimmed) > 0:
            yield trimmed


def _iter_single_interpolated_parallel(
    point: PIPoint,
    windows: tuple[tuple[datetime, datetime], ...],
    span: AFTimeSpan,
    *,
    descending: bool,
    filter_expression: str | None,
    include_filtered: bool,
    af_page_type: PIPageType,
    page_size: int,
    timeout_seconds: float,
    max_concurrency: int,
) -> Iterator[PointColumns]:
    af_ranges = convert.to_af_time_range_list(
        convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows
    )
    boundary_state: CursorBoundary | None = None
    with translate_errors():
        stream = bridge.iter_parallel_interpolated(
            _point_list((point,)),
            af_ranges,
            span,
            filter_expression,
            include_filtered,
            af_page_type,
            page_size,
            timeout_seconds,
            max_concurrency,
        )
        if stream is None:
            return
        with closing(stream):
            for _, result in stream:
                if isinstance(result, PointError):
                    raise PointDataError(result.message)
                step = advance_chunk_cursor(
                    result.timestamps_us,
                    boundary_state,
                    descending=descending,
                    max_count=None,
                )
                boundary_state = step.next_boundary
                trimmed = slice_point_columns(result, step.skip_count)
                if len(trimmed) > 0:
                    yield trimmed


def _iter_bulk_interpolated_parallel(
    resolved: ResolvedPoints,
    windows: tuple[tuple[datetime, datetime], ...],
    span: AFTimeSpan,
    *,
    descending: bool,
    filter_expression: str | None,
    include_filtered: bool,
    af_page_type: PIPageType,
    page_size: int,
    timeout_seconds: float,
    max_concurrency: int,
) -> Iterator[ColumnsResult]:
    if resolved._found_points:
        af_ranges = convert.to_af_time_range_list(
            convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows
        )
        boundaries: dict[str, CursorBoundary] = {}
        with translate_errors():
            stream = bridge.iter_parallel_interpolated(
                resolved._point_list,
                af_ranges,
                span,
                filter_expression,
                include_filtered,
                af_page_type,
                page_size,
                timeout_seconds,
                max_concurrency,
            )
            if stream is not None:
                with closing(stream):
                    for _, result in stream:
                        if isinstance(result, PointError):
                            yield result
                            continue
                        name = result.point_name
                        step = advance_chunk_cursor(
                            result.timestamps_us,
                            boundaries.get(name),
                            descending=descending,
                            max_count=None,
                        )
                        if step.next_boundary is not None:
                            boundaries[name] = step.next_boundary
                        trimmed = slice_point_columns(result, step.skip_count)
                        if len(trimmed) > 0:
                            yield trimmed
    yield from resolved._missing_errors


def _iter_bulk_interpolated_chunked(
    resolved: ResolvedPoints,
    windows: tuple[tuple[datetime, datetime], ...],
    span: AFTimeSpan,
    *,
    descending: bool,
    filter_expression: str | None,
    include_filtered: bool,
    make_paging: Callable[[], PIPagingConfiguration],
) -> Iterator[ColumnsResult]:
    if resolved._found_points:
        boundaries: dict[str, CursorBoundary] = {}
        for w_start, w_end in windows:
            af_range = convert.to_af_time_range(w_start, w_end)
            paging = make_paging()
            with translate_errors(paging):
                stream = resolved._point_list.InterpolatedValues(
                    af_range, span, filter_expression, include_filtered, paging
                )
            for result in _iter_stream_columns(stream, paging):
                if isinstance(result, PointError):
                    yield result
                    continue
                name = result.point_name
                step = advance_chunk_cursor(
                    result.timestamps_us,
                    boundaries.get(name),
                    descending=descending,
                    max_count=None,
                )
                if step.next_boundary is not None:
                    boundaries[name] = step.next_boundary
                trimmed = slice_point_columns(result, step.skip_count)
                if len(trimmed) > 0:
                    yield trimmed
    yield from resolved._missing_errors


def _collect_single_columns(point_name: str, chunks: Iterator[PointColumns]) -> PointColumns:
    collected = list(chunks)
    if not collected:
        return point_columns_from_parts(point_name, (), (), ())
    return concat_point_columns(collected)


def _collect_single_summaries(
    point_name: str, chunks: Iterator[PointSummaryColumns]
) -> PointSummaryColumns:
    collected = list(chunks)
    if not collected:
        return PointSummaryColumns(point_name, {})
    if len(collected) == 1:
        return collected[0]
    return concat_point_summary_columns(collected)


def _empty_columns(point_name: str) -> PointColumns:
    return point_columns_from_parts(point_name, (), (), ())


def _collect_bulk_columns(
    resolved: ResolvedPoints, stream: Iterator[ColumnsResult]
) -> tuple[ColumnsResult, ...]:
    return _collect_bulk(resolved, stream, concat_point_columns, _empty_columns)


def _collect_bulk[T: (PointColumns, PointSummaryColumns)](
    resolved: ResolvedPoints,
    stream: Iterator[T | PointError],
    concat: Callable[[list[T]], T],
    empty: Callable[[str], T],
) -> tuple[T | PointError, ...]:
    """一括のチャンク列をタグごとに結合し、要求の順に並べる。データエラーのタグはエラーにする。"""
    chunks_by_name: dict[str, list[T]] = {}
    errors_by_name: dict[str, PointError] = {}
    for item in stream:
        if isinstance(item, PointError):
            if item.kind is PointErrorKind.DATA_ERROR and item.point_name not in errors_by_name:
                errors_by_name[item.point_name] = item
                chunks_by_name.pop(item.point_name, None)
            continue
        if item.point_name in errors_by_name:
            continue
        chunks_by_name.setdefault(item.point_name, []).append(item)

    assembled: list[T | PointError] = []
    for name in resolved.found_tags:
        if name in errors_by_name:
            assembled.append(errors_by_name[name])
        else:
            tag_chunks = chunks_by_name.get(name)
            if not tag_chunks:
                assembled.append(empty(name))
            elif len(tag_chunks) == 1:
                assembled.append(tag_chunks[0])
            else:
                assembled.append(concat(tag_chunks))
    return order_results(resolved.requested_tags, assembled)


def _point_list(points: Iterable[PIPoint]) -> PIPointList:
    """PIPointList を作る（Python の list を渡さず、1 件ずつ追加する）。"""
    point_list = PIPointList()
    for point in points:
        point_list.Add(point)
    return point_list


def _bulk_value(value: AFValue) -> ValueResult:
    error = convert.wrapped_value_error(value)
    if error is not None:
        return error
    return PointValue(convert.value_point_name(value), convert.to_pi_value(value))


def _bulk_values(values: AFValues) -> ValuesResult:
    error = convert.wrapped_error(values)
    if error is not None:
        return error
    return convert.to_point_values(convert.point_name(values), values)


def _bulk_columns(values: AFValues) -> ColumnsResult:
    error = convert.wrapped_error(values)
    if error is not None:
        return error
    return convert.to_point_columns(convert.point_name(values), values)


def _to_summaries(name: str, result: Dictionary[AFSummaryTypes, AFValues]) -> PointSummaries:
    # IDictionary の反復は .NET と同じく KeyValuePair（pythonnet は .NET のコレクションを
    # Python の dict に変換しない）
    keys: list[int] = []
    groups: list[tuple[PIValue, ...]] = []
    for pair in result:
        keys.append(convert.enum_value(pair.Key))
        groups.append(convert.to_pi_values(pair.Value))
    return point_summaries_from_parts(name, keys, groups)


def _to_summary(name: str, result: Dictionary[AFSummaryTypes, AFValue]) -> PointSummaries:
    keys: list[int] = []
    groups: list[tuple[PIValue, ...]] = []
    for pair in result:
        keys.append(convert.enum_value(pair.Key))
        groups.append((convert.to_pi_value(pair.Value),))
    return point_summaries_from_parts(name, keys, groups)


def _bulk_summaries(result: Dictionary[AFSummaryTypes, AFValues]) -> SummariesResult:
    name = convert.summaries_point_name(result)
    error = convert.summaries_error(result)
    if error is not None:
        return error
    return _to_summaries(name, result)


def _bulk_summary(result: Dictionary[AFSummaryTypes, AFValue]) -> SummariesResult:
    name = convert.summary_point_name(result)
    error = convert.summary_error(result)
    if error is not None:
        return error
    return _to_summary(name, result)


def _bulk_summaries_columns(result: Dictionary[AFSummaryTypes, AFValues]) -> SummaryColumnsResult:
    name = convert.summaries_point_name(result)
    error = convert.summaries_error(result)
    if error is not None:
        return error
    return convert.to_point_summary_columns(name, result)


def _bulk_summary_columns(result: Dictionary[AFSummaryTypes, AFValue]) -> SummaryColumnsResult:
    name = convert.summary_point_name(result)
    error = convert.summary_error(result)
    if error is not None:
        return error
    return convert.summary_to_point_summary_columns(name, result)
