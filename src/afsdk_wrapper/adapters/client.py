"""公開 API: PIClient・ResolvedPoints（docs/api.md の「PIClient」）。

import 時に OSIsoft.AF を読み込むため、本番では先に load_afsdk() を呼ぶ。
"""

from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from datetime import timedelta
from typing import overload

from OSIsoft.AF import AFListResults
from OSIsoft.AF.Asset import AFValue, AFValues
from OSIsoft.AF.PI import (
    PIPageType,
    PIPagingConfiguration,
    PIPoint,
    PIPointList,
    PIServer,
    PIServers,
)
from OSIsoft.AF.Time import AFTime, AFTimeRange
from System.Collections.Generic import List

from afsdk_wrapper.adapters import bridge, convert
from afsdk_wrapper.adapters._streaming import (
    BulkPaging,
    ResolvedPointsLike,
    Retrieval,
    ascii_lower,
    build_paging_config,
    bulk_summaries,
    bulk_summary,
    bulk_value,
    bulk_values,
    chain_missing,
    check_max_concurrency,
    check_non_negative,
    check_nonzero_span,
    check_times_sequence,
    collect_bulk,
    collect_bulk_columns,
    collect_single_columns,
    collect_single_summaries,
    empty_summary_columns,
    is_empty_columns,
    is_empty_summary_columns,
    iter_bulk_by_count_chunked,
    iter_bulk_interpolated_chunked,
    iter_bulk_interpolated_parallel,
    iter_bulk_recorded_chunked,
    iter_bulk_recorded_parallel,
    iter_bulk_requests,
    iter_by_count_pages,
    iter_parallel_non_windowed,
    iter_single_interpolated_chunked,
    iter_single_interpolated_parallel,
    iter_single_parallel,
    iter_single_recorded_chunked,
    iter_single_recorded_parallel,
    iter_single_requests,
    iter_stream_columns,
    iter_summaries_stream,
    iter_summary_stream,
    plan_summary_windows,
    point_list,
    prepare_interpolated_chunks,
    prepare_recorded_chunks,
    run_bulk,
    to_summaries,
    to_summary,
)
from afsdk_wrapper.adapters.convert import IntervalInput, TimeInput
from afsdk_wrapper.adapters.errors import (
    PointNotFoundError,
    ServerNotFoundError,
)
from afsdk_wrapper.adapters.net_errors import translate_errors
from afsdk_wrapper.core import (
    BoundaryType,
    CalculationBasis,
    ColumnsResult,
    InvalidArgumentError,
    PageType,
    PointColumns,
    PointError,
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
    check_monotonic_times,
    check_positive,
    concat_point_summary_columns,
    order_result_indices,
    order_results,
)

Tags = list[str] | tuple[str, ...]
"""複数のタグ名（一括取得）。"""

DEFAULT_PAGE_SIZE = 1000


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
        resolved_point_list: PIPointList,
        point_by_key: dict[str, PIPoint],
        missing_errors: tuple[PointError, ...],
    ) -> None:
        self._server = server
        self._server_key = ascii_lower(server.Name)
        self._requested_tags = requested_tags
        self._found_points = found_points
        self._found_tags = tuple(point.Name for point in found_points)
        self._point_list = resolved_point_list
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
        build_paging_config(page_size, page_type, operation_timeout)
        self._server = server
        self._server_key = ascii_lower(server.Name)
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
        with translate_errors():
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
            key = ascii_lower(point.Name)
            if key not in point_by_key:
                point_by_key[key] = point
                unique_points.append(point)
        found_names = [point.Name for point in unique_points]
        plan = order_result_indices(requested, found_names)
        seen_missing: set[str] = set()
        missing_errors: list[PointError] = []
        for item in plan:
            if isinstance(item, PointError):
                key = ascii_lower(item.point_name)
                if key not in seen_missing:
                    seen_missing.add(key)
                    missing_errors.append(item)
        return ResolvedPoints(
            self._server,
            requested,
            tuple(unique_points),
            point_list(unique_points),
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
        check_non_negative("max_count", max_count)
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
        retrieval = self._recorded_retrieval(
            start,
            end,
            boundary,
            max_count=max_count,
            window=window,
            chunk_max_count=chunk_max_count,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency, parallel_method=bridge.PARALLEL_RECORDED
            ),
        )
        return self._collect_columns(tags, retrieval)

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
        retrieval = self._recorded_retrieval(
            start,
            end,
            boundary,
            max_count=0,
            window=window,
            chunk_max_count=chunk_max_count,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_RECORDED,
            ),
        )
        return self._iterate(tags, retrieval)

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
        check_nonzero_span("interval", interval, span)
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
        retrieval = self._interpolated_retrieval(
            start,
            end,
            interval,
            window=window,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency, parallel_method=bridge.PARALLEL_INTERPOLATED
            ),
        )
        return self._collect_columns(tags, retrieval)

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
        retrieval = self._interpolated_retrieval(
            start,
            end,
            interval,
            window=window,
            filter_expression=filter_expression,
            include_filtered=include_filtered,
            paging=self._bulk_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_INTERPOLATED,
            ),
        )
        return self._iterate(tags, retrieval)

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
        check_times_sequence(times)
        af_time_items = [convert.to_af_time(time) for time in times]
        check_monotonic_times([time.UtcSeconds for time in af_time_items])
        af_times = convert.af_time_list(af_time_items)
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
        retrieval = self._plot_retrieval(
            start,
            end,
            intervals,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency, parallel_method=bridge.PARALLEL_PLOT
            ),
        )
        return self._collect_columns(tags, retrieval)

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
        retrieval = self._plot_retrieval(
            start,
            end,
            intervals,
            paging=self._bulk_paging(
                page_type=page_type,
                page_size=page_size,
                operation_timeout=operation_timeout,
                max_concurrency=max_concurrency,
                parallel_method=bridge.PARALLEL_PLOT,
            ),
        )
        return self._iterate(tags, retrieval)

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
        check_nonzero_span("duration", duration, span)
        af_types = convert.to_af_summary_types(summary_types)
        af_basis = convert.to_af_calculation_basis(basis)
        af_timestamp = convert.to_af_timestamp_calculation(timestamp)
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                result = point.Summaries(time_range, span, af_types, af_basis, af_timestamp)
                return to_summaries(point.Name, result)
        resolved = self._ensure_resolved(tags)
        results: list[SummariesResult] = []
        if resolved._found_points:
            paging = self._make_paging_config()
            with translate_errors(paging):
                bulk = resolved._point_list.Summaries(
                    time_range, span, af_types, af_basis, af_timestamp, paging
                )
                results = [bulk_summaries(result) for result in bulk]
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
        retrieval, empty_summary = self._summaries_retrieval(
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
        return self._collect_summaries(tags, retrieval, empty_summary)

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
        retrieval, _ = self._summaries_retrieval(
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
                return to_summary(point.Name, result)
        resolved = self._ensure_resolved(tags)
        results: list[SummariesResult] = []
        if resolved._found_points:
            paging = self._make_paging_config()
            with translate_errors(paging):
                bulk = resolved._point_list.Summary(
                    time_range, af_types, af_basis, af_timestamp, paging
                )
                results = [bulk_summary(result) for result in bulk]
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
        retrieval, empty_summary = self._summary_retrieval(
            start,
            end,
            summary_types,
            basis,
            timestamp,
            paging=self._bulk_paging(
                max_concurrency=max_concurrency, parallel_method=bridge.PARALLEL_SUMMARY
            ),
        )
        return self._collect_summaries(tags, retrieval, empty_summary)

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
        retrieval, _ = self._summary_retrieval(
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
        return build_paging_config(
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
                results = [bulk_value(value) for value in list_results.Results]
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
                results = [bulk_values(values) for values in bulk(resolved._point_list, paging)]
        return order_results(resolved.requested_tags, results)

    def _bulk_paging(
        self,
        *,
        page_type: PageType | None = None,
        page_size: int | None = None,
        operation_timeout: timedelta | None = None,
        max_concurrency: int,
        parallel_method: str,
    ) -> BulkPaging:
        """並列度とページング設定を呼び出し時に検証し、一括取得のページング方法を決める。

        max_concurrency が 2 以上で、C# ブリッジに parallel_method の並列取得があれば並列取得を使う
        （旧版の DLL でメソッドがなければ直列の経路にフォールバックする）。
        """
        check_max_concurrency(max_concurrency)
        self._make_paging_config(
            page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
        )
        parallel: tuple[PIPageType, int, float] | None = None
        if max_concurrency > 1 and bridge.supports_parallel(parallel_method):
            parallel = self._resolve_parallel_paging(
                page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
            )
        return BulkPaging(
            make_config=lambda: self._make_paging_config(
                page_type=page_type, page_size=page_size, operation_timeout=operation_timeout
            ),
            parallel=parallel,
            max_concurrency=max_concurrency,
        )

    def _iterate[T](
        self, tags: str | BulkTags, retrieval: Retrieval[T]
    ) -> Iterator[T] | Iterator[T | PointError]:
        if isinstance(tags, str):
            return retrieval.single(self._find_one(tags))
        return run_bulk(retrieval, self._ensure_resolved(tags))

    def _collect_columns(
        self, tags: str | BulkTags, retrieval: Retrieval[PointColumns]
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            return collect_single_columns(point.Name, retrieval.single(point))
        resolved = self._ensure_resolved(tags)
        return collect_bulk_columns(resolved, run_bulk(retrieval, resolved))

    def _collect_summaries(
        self,
        tags: str | BulkTags,
        retrieval: Retrieval[PointSummaryColumns],
        empty: Callable[[str], PointSummaryColumns],
    ) -> PointSummaryColumns | tuple[SummaryColumnsResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            return collect_single_summaries(point.Name, retrieval.single(point), empty)
        resolved = self._ensure_resolved(tags)
        return collect_bulk(
            resolved,
            run_bulk(retrieval, resolved),
            concat_point_summary_columns,
            empty,
        )

    def _recorded_retrieval(
        self,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType,
        *,
        max_count: int,
        window: timedelta | None,
        chunk_max_count: int | None,
        filter_expression: str | None,
        include_filtered: bool,
        paging: BulkPaging,
    ) -> Retrieval[PointColumns]:
        check_non_negative("max_count", max_count)
        parallel = paging.parallel
        if window is None and chunk_max_count is None:
            time_range = convert.to_af_time_range(start, end)
            af_boundary = convert.to_af_boundary_type(boundary)

            def single_unsplit(point: PIPoint) -> Iterator[PointColumns]:
                name = point.Name
                return iter_single_requests(
                    (time_range,),
                    lambda af_range: convert.to_point_columns(
                        name,
                        point.RecordedValues(
                            af_range, af_boundary, filter_expression, include_filtered, max_count
                        ),
                    ),
                )

            def bulk_unsplit(resolved: ResolvedPointsLike) -> Iterator[ColumnsResult]:
                def serial_bulk() -> Iterator[ColumnsResult]:
                    return chain_missing(
                        iter_bulk_requests(
                            resolved,
                            (time_range,),
                            lambda pts, af_range, cfg: pts.RecordedValues(
                                af_range,
                                af_boundary,
                                filter_expression,
                                include_filtered,
                                cfg,
                                max_count,
                            ),
                            iter_stream_columns,
                            paging.make_config,
                        ),
                        resolved._missing_errors,
                    )

                if parallel is not None:
                    parallel_cfg = parallel
                    return iter_parallel_non_windowed(
                        lambda: bridge.iter_parallel_recorded(
                            resolved._point_list,
                            convert.to_af_time_range_list((time_range,)),
                            af_boundary,
                            filter_expression,
                            include_filtered,
                            max_count,
                            *parallel_cfg,
                            paging.max_concurrency,
                        ),
                        resolved._missing_errors,
                        serial_bulk,
                    )
                return serial_bulk()

            return Retrieval(single_unsplit, bulk_unsplit)

        if max_count > 0:
            raise InvalidArgumentError(
                "max_count cannot be combined with window or chunk_max_count"
            )
        windows, af_boundary, descending = prepare_recorded_chunks(
            start,
            end,
            boundary,
            window,
            chunk_max_count,
            include_filtered=include_filtered,
        )

        def single_chunked(point: PIPoint) -> Iterator[PointColumns]:
            def serial_single() -> Iterator[PointColumns]:
                return iter_single_recorded_chunked(
                    point,
                    windows,
                    af_boundary,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                )

            if parallel is not None and len(windows) > 1:
                parallel_cfg = parallel
                return iter_single_recorded_parallel(
                    point,
                    windows,
                    af_boundary,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                    parallel=parallel_cfg,
                    max_concurrency=paging.max_concurrency,
                    fallback_serial=serial_single,
                )
            return serial_single()

        def bulk_chunked(resolved: ResolvedPointsLike) -> Iterator[ColumnsResult]:
            def serial_bulk() -> Iterator[ColumnsResult]:
                return iter_bulk_recorded_chunked(
                    resolved,
                    windows,
                    af_boundary,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                    make_paging=paging.make_config,
                )

            if parallel is not None:
                parallel_cfg = parallel
                return iter_bulk_recorded_parallel(
                    resolved,
                    windows,
                    af_boundary,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                    parallel=parallel_cfg,
                    max_concurrency=paging.max_concurrency,
                    fallback_serial=serial_bulk,
                )
            return serial_bulk()

        return Retrieval(single_chunked, bulk_chunked)

    def _interpolated_retrieval(
        self,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        window: timedelta | None,
        filter_expression: str | None,
        include_filtered: bool,
        paging: BulkPaging,
    ) -> Retrieval[PointColumns]:
        parallel = paging.parallel
        if window is None:
            time_range = convert.to_af_time_range(start, end)
            span = convert.to_af_time_span(interval)
            check_nonzero_span("interval", interval, span)

            def single_unsplit(point: PIPoint) -> Iterator[PointColumns]:
                name = point.Name
                return iter_single_requests(
                    (time_range,),
                    lambda af_range: convert.to_point_columns(
                        name,
                        point.InterpolatedValues(
                            af_range, span, filter_expression, include_filtered
                        ),
                    ),
                )

            def bulk_unsplit(resolved: ResolvedPointsLike) -> Iterator[ColumnsResult]:
                def serial_bulk() -> Iterator[ColumnsResult]:
                    return chain_missing(
                        iter_bulk_requests(
                            resolved,
                            (time_range,),
                            lambda pts, af_range, cfg: pts.InterpolatedValues(
                                af_range, span, filter_expression, include_filtered, cfg
                            ),
                            iter_stream_columns,
                            paging.make_config,
                        ),
                        resolved._missing_errors,
                    )

                if parallel is not None:
                    parallel_cfg = parallel
                    return iter_parallel_non_windowed(
                        lambda: bridge.iter_parallel_interpolated(
                            resolved._point_list,
                            convert.to_af_time_range_list((time_range,)),
                            span,
                            filter_expression,
                            include_filtered,
                            *parallel_cfg,
                            paging.max_concurrency,
                        ),
                        resolved._missing_errors,
                        serial_bulk,
                    )
                return serial_bulk()

            return Retrieval(single_unsplit, bulk_unsplit)

        windows, span, descending = prepare_interpolated_chunks(
            start, end, interval, window, include_filtered=include_filtered
        )

        def single_chunked(point: PIPoint) -> Iterator[PointColumns]:
            def serial_single() -> Iterator[PointColumns]:
                return iter_single_interpolated_chunked(
                    point,
                    windows,
                    span,
                    descending=descending,
                    filter_expression=filter_expression,
                )

            if parallel is not None and len(windows) > 1:
                parallel_cfg = parallel
                return iter_single_interpolated_parallel(
                    point,
                    windows,
                    span,
                    descending=descending,
                    filter_expression=filter_expression,
                    parallel=parallel_cfg,
                    max_concurrency=paging.max_concurrency,
                    fallback_serial=serial_single,
                )
            return serial_single()

        def bulk_chunked(resolved: ResolvedPointsLike) -> Iterator[ColumnsResult]:
            def serial_bulk() -> Iterator[ColumnsResult]:
                return iter_bulk_interpolated_chunked(
                    resolved,
                    windows,
                    span,
                    descending=descending,
                    filter_expression=filter_expression,
                    make_paging=paging.make_config,
                )

            if parallel is not None:
                parallel_cfg = parallel
                return iter_bulk_interpolated_parallel(
                    resolved,
                    windows,
                    span,
                    descending=descending,
                    filter_expression=filter_expression,
                    parallel=parallel_cfg,
                    max_concurrency=paging.max_concurrency,
                    fallback_serial=serial_bulk,
                )
            return serial_bulk()

        return Retrieval(single_chunked, bulk_chunked)

    def _plot_retrieval(
        self,
        start: TimeInput,
        end: TimeInput,
        intervals: int,
        *,
        paging: BulkPaging,
    ) -> Retrieval[PointColumns]:
        check_positive("intervals", intervals)
        time_range = convert.to_af_time_range(start, end)
        parallel = paging.parallel

        def single(point: PIPoint) -> Iterator[PointColumns]:
            name = point.Name
            return iter_single_requests(
                (time_range,),
                lambda af_range: convert.to_point_columns(
                    name, point.PlotValues(af_range, intervals)
                ),
            )

        def bulk(resolved: ResolvedPointsLike) -> Iterator[ColumnsResult]:
            def serial_bulk() -> Iterator[ColumnsResult]:
                return chain_missing(
                    iter_bulk_requests(
                        resolved,
                        (time_range,),
                        lambda pts, af_range, cfg: pts.PlotValues(af_range, intervals, cfg),
                        iter_stream_columns,
                        paging.make_config,
                    ),
                    resolved._missing_errors,
                )

            if parallel is not None:
                parallel_cfg = parallel
                return iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_plot(
                        resolved._point_list,
                        convert.to_af_time_range_list((time_range,)),
                        intervals,
                        *parallel_cfg,
                        paging.max_concurrency,
                    ),
                    resolved._missing_errors,
                    serial_bulk,
                )
            return serial_bulk()

        return Retrieval(single, bulk)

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
        paging: BulkPaging,
    ) -> tuple[Retrieval[PointSummaryColumns], Callable[[str], PointSummaryColumns]]:
        requested_types = tuple(dict.fromkeys(summary_types))
        af_types = convert.to_af_summary_types(requested_types)
        af_basis = convert.to_af_calculation_basis(basis)
        af_timestamp = convert.to_af_timestamp_calculation(timestamp)
        ranges: tuple[AFTimeRange, ...]
        if window is None:
            span = convert.to_af_time_span(duration)
            check_nonzero_span("duration", duration, span)
            ranges = (convert.to_af_time_range(start, end),)
            skip_empty: Callable[[PointSummaryColumns], bool] | None = None
        else:
            windows = plan_summary_windows(start, end, duration, window, basis)
            span = convert.to_af_time_span(duration)
            ranges = tuple(convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows)
            skip_empty = is_empty_summary_columns
        parallel = paging.parallel

        def open_parallel(
            pts: PIPointList, parallel_cfg: tuple[PIPageType, int, float]
        ) -> Generator[tuple[int, SummaryColumnsResult], None, None] | None:
            return bridge.iter_parallel_summaries(
                pts,
                convert.to_af_time_range_list(ranges),
                span,
                af_types,
                af_basis,
                af_timestamp,
                *parallel_cfg,
                paging.max_concurrency,
            )

        def single(point: PIPoint) -> Iterator[PointSummaryColumns]:
            name = point.Name

            def serial_single() -> Iterator[PointSummaryColumns]:
                return iter_single_requests(
                    ranges,
                    lambda af_range: convert.to_point_summary_columns(
                        name, point.Summaries(af_range, span, af_types, af_basis, af_timestamp)
                    ),
                    skip_empty=skip_empty,
                )

            if parallel is not None and len(ranges) > 1:
                parallel_cfg = parallel
                return iter_single_parallel(
                    lambda: open_parallel(point_list((point,)), parallel_cfg),
                    serial_single,
                    skip_empty=skip_empty,
                )
            return serial_single()

        def bulk(resolved: ResolvedPointsLike) -> Iterator[SummaryColumnsResult]:
            def serial_bulk() -> Iterator[SummaryColumnsResult]:
                return chain_missing(
                    iter_bulk_requests(
                        resolved,
                        ranges,
                        lambda pts, af_range, config: pts.Summaries(
                            af_range, span, af_types, af_basis, af_timestamp, config
                        ),
                        iter_summaries_stream,
                        paging.make_config,
                        skip_empty=skip_empty,
                    ),
                    resolved._missing_errors,
                )

            if parallel is not None:
                parallel_cfg = parallel
                return iter_parallel_non_windowed(
                    lambda: open_parallel(resolved._point_list, parallel_cfg),
                    resolved._missing_errors,
                    serial_bulk,
                    skip_empty=skip_empty,
                )
            return serial_bulk()

        return Retrieval(single, bulk), lambda name: empty_summary_columns(name, requested_types)

    def _summary_retrieval(
        self,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis,
        timestamp: TimestampCalculation,
        *,
        paging: BulkPaging,
    ) -> tuple[Retrieval[PointSummaryColumns], Callable[[str], PointSummaryColumns]]:
        time_range = convert.to_af_time_range(start, end)
        requested_types = tuple(dict.fromkeys(summary_types))
        af_types = convert.to_af_summary_types(requested_types)
        af_basis = convert.to_af_calculation_basis(basis)
        af_timestamp = convert.to_af_timestamp_calculation(timestamp)
        parallel = paging.parallel

        def single(point: PIPoint) -> Iterator[PointSummaryColumns]:
            name = point.Name
            return iter_single_requests(
                (time_range,),
                lambda af_range: convert.summary_to_point_summary_columns(
                    name, point.Summary(af_range, af_types, af_basis, af_timestamp)
                ),
            )

        def bulk(resolved: ResolvedPointsLike) -> Iterator[SummaryColumnsResult]:
            def serial_bulk() -> Iterator[SummaryColumnsResult]:
                return chain_missing(
                    iter_bulk_requests(
                        resolved,
                        (time_range,),
                        lambda pts, af_range, config: pts.Summary(
                            af_range, af_types, af_basis, af_timestamp, config
                        ),
                        iter_summary_stream,
                        paging.make_config,
                    ),
                    resolved._missing_errors,
                )

            if parallel is not None:
                parallel_cfg = parallel
                return iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_summary(
                        resolved._point_list,
                        time_range,
                        af_types,
                        af_basis,
                        af_timestamp,
                        *parallel_cfg,
                        paging.max_concurrency,
                    ),
                    resolved._missing_errors,
                    serial_bulk,
                )
            return serial_bulk()

        return Retrieval(single, bulk), lambda name: empty_summary_columns(name, requested_types)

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
        paging: BulkPaging,
    ) -> Retrieval[PointColumns]:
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
                return iter_single_requests(
                    (af_start,),
                    lambda time: convert.to_point_columns(
                        name,
                        point.RecordedValuesByCount(
                            time, count, forward, af_boundary, filter_expression, include_filtered
                        ),
                    ),
                )
            return iter_by_count_pages(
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

        def bulk(resolved: ResolvedPointsLike) -> Iterator[ColumnsResult]:
            def serial_first_pages() -> Iterator[ColumnsResult]:
                return iter_bulk_requests(
                    resolved,
                    (af_start,),
                    lambda pts, time, config: pts.RecordedValuesByCount(
                        time,
                        first_count,
                        forward,
                        af_boundary,
                        filter_expression,
                        include_filtered,
                        config,
                    ),
                    iter_stream_columns,
                    paging.make_config,
                )

            first_pages: Iterator[ColumnsResult]
            if parallel is not None:
                parallel_cfg = parallel
                first_pages = iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_recorded_by_count(
                        resolved._point_list,
                        af_start,
                        first_count,
                        forward,
                        af_boundary,
                        filter_expression,
                        include_filtered,
                        *parallel_cfg,
                        paging.max_concurrency,
                    ),
                    (),
                    serial_first_pages,
                )
            else:
                first_pages = serial_first_pages()
            if chunk_max_count is None:
                return chain_missing(first_pages, resolved._missing_errors)
            return iter_bulk_by_count_chunked(
                resolved,
                first_pages,
                count=count,
                first_count=first_count,
                forward=forward,
                af_boundary=af_boundary,
                chunk_max_count=chunk_max_count,
                filter_expression=filter_expression,
            )

        return Retrieval(single, bulk)

    def _interpolated_by_count_retrieval(
        self,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None,
        include_filtered: bool,
        paging: BulkPaging,
    ) -> Retrieval[PointColumns]:
        check_positive("count", count)
        time_range = convert.to_af_time_range(start, end)
        parallel = paging.parallel

        def single(point: PIPoint) -> Iterator[PointColumns]:
            name = point.Name
            return iter_single_requests(
                (time_range,),
                lambda af_range: convert.to_point_columns(
                    name,
                    point.InterpolatedValuesByCount(
                        af_range, count, filter_expression, include_filtered
                    ),
                ),
            )

        def bulk(resolved: ResolvedPointsLike) -> Iterator[ColumnsResult]:
            def serial_bulk() -> Iterator[ColumnsResult]:
                return chain_missing(
                    iter_bulk_requests(
                        resolved,
                        (time_range,),
                        lambda pts, af_range, config: pts.InterpolatedValuesByCount(
                            af_range, count, filter_expression, include_filtered, config
                        ),
                        iter_stream_columns,
                        paging.make_config,
                    ),
                    resolved._missing_errors,
                )

            if parallel is not None:
                parallel_cfg = parallel
                return iter_parallel_non_windowed(
                    lambda: bridge.iter_parallel_interpolated_by_count(
                        resolved._point_list,
                        time_range,
                        count,
                        filter_expression,
                        include_filtered,
                        *parallel_cfg,
                        paging.max_concurrency,
                    ),
                    resolved._missing_errors,
                    serial_bulk,
                )
            return serial_bulk()

        return Retrieval(single, bulk)

    def _at_times_retrieval(
        self,
        times: Sequence[TimeInput],
        *,
        chunk_size: int | None,
        filter_expression: str | None,
        include_filtered: bool,
        paging: BulkPaging,
    ) -> Retrieval[PointColumns]:
        check_times_sequence(times)
        af_times = [convert.to_af_time(time) for time in times]
        if chunk_size is not None:
            check_positive("chunk_size", chunk_size)
            if include_filtered:
                raise InvalidArgumentError(
                    "chunk_size cannot be combined with include_filtered=True"
                )
        check_monotonic_times([time.UtcSeconds for time in af_times])
        times_per_chunk = len(af_times) if chunk_size is None else chunk_size
        chunk_count = (
            1
            if chunk_size is None or not af_times
            else (len(af_times) + chunk_size - 1) // chunk_size
        )
        skip_empty: Callable[[PointColumns], bool] | None = (
            is_empty_columns if chunk_size is not None else None
        )
        # C# ブリッジの並列取得は空の時刻の列を受け付けないため、空なら直列で 1 回だけ呼ぶ
        parallel = paging.parallel if af_times else None

        def build_serial_chunks() -> tuple[List[AFTime], ...]:
            if chunk_size is None:
                return (convert.af_time_list(af_times),)
            return tuple(
                convert.af_time_list(af_times[index : index + chunk_size])
                for index in range(0, len(af_times), chunk_size)
            ) or (convert.af_time_list(()),)

        def open_parallel(
            pts: PIPointList, parallel_cfg: tuple[PIPageType, int, float]
        ) -> Generator[tuple[int, ColumnsResult], None, None] | None:
            return bridge.iter_parallel_interpolated_at_times(
                pts,
                convert.af_time_list(af_times),
                times_per_chunk,
                filter_expression,
                include_filtered,
                *parallel_cfg,
                paging.max_concurrency,
            )

        def single(point: PIPoint) -> Iterator[PointColumns]:
            name = point.Name

            def serial_single() -> Iterator[PointColumns]:
                return iter_single_requests(
                    build_serial_chunks(),
                    lambda chunk: convert.to_point_columns(
                        name,
                        point.InterpolatedValuesAtTimes(chunk, filter_expression, include_filtered),
                    ),
                    skip_empty=skip_empty,
                )

            if parallel is not None and chunk_count > 1:
                parallel_cfg = parallel
                return iter_single_parallel(
                    lambda: open_parallel(point_list((point,)), parallel_cfg),
                    serial_single,
                    skip_empty=skip_empty,
                )
            return serial_single()

        def bulk(resolved: ResolvedPointsLike) -> Iterator[ColumnsResult]:
            def serial_bulk() -> Iterator[ColumnsResult]:
                return chain_missing(
                    iter_bulk_requests(
                        resolved,
                        build_serial_chunks(),
                        lambda pts, chunk, config: pts.InterpolatedValuesAtTimes(
                            chunk, filter_expression, include_filtered, config
                        ),
                        iter_stream_columns,
                        paging.make_config,
                        skip_empty=skip_empty,
                    ),
                    resolved._missing_errors,
                )

            if parallel is not None:
                parallel_cfg = parallel
                return iter_parallel_non_windowed(
                    lambda: open_parallel(resolved._point_list, parallel_cfg),
                    resolved._missing_errors,
                    serial_bulk,
                    skip_empty=skip_empty,
                )
            return serial_bulk()

        return Retrieval(single, bulk)
