"""公開 API: PIClient（adapters/README.md の「公開 API」）。

import 時に OSIsoft.AF を読み込むため、本番では先に load_afsdk() を呼ぶ。
"""

from collections.abc import Callable, Iterable, Sequence
from typing import overload

from OSIsoft.AF import AFListResults
from OSIsoft.AF.Asset import AFValue, AFValues
from OSIsoft.AF.Data import AFSummaryTypes
from OSIsoft.AF.PI import (
    PIPageType,
    PIPagingConfiguration,
    PIPoint,
    PIPointList,
    PIServer,
    PIServers,
)
from System.Collections.Generic import Dictionary

from afsdk_wrapper.adapters import convert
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
    InvalidArgumentError,
    PIValue,
    PointColumns,
    PointError,
    PointErrorKind,
    PointInfo,
    PointSummaries,
    PointValue,
    PointValues,
    RetrievalMode,
    SummariesResult,
    SummaryType,
    TimestampCalculation,
    ValueResult,
    ValuesResult,
    check_positive,
    order_results,
    point_summaries_from_parts,
)

Tags = list[str] | tuple[str, ...]
"""複数のタグ名（一括取得）。"""

DEFAULT_PAGE_SIZE = 1000


class PIClient:
    """PI Data Archive への接続。connect() で作る。"""

    __slots__ = ("_server", "_paging")

    def __init__(self, server: PIServer, page_size: int = DEFAULT_PAGE_SIZE) -> None:
        check_positive("page_size", page_size)
        self._server = server
        self._paging = PIPagingConfiguration(PIPageType.TagCount, page_size)

    @staticmethod
    def connect(server_name: str | None = None, page_size: int = DEFAULT_PAGE_SIZE) -> "PIClient":
        """PI Data Archive に接続する。server_name が None なら既定のサーバー。"""
        servers = PIServers()
        server = servers.DefaultPIServer if server_name is None else servers[server_name]
        if server is None:
            raise ServerNotFoundError(
                "no default PI Data Archive" if server_name is None else server_name
            )
        return PIClient(server, page_size)

    @property
    def server_name(self) -> str:
        return self._server.Name

    def find_points(
        self, name_filter: str, source_filter: str | None = None
    ) -> tuple[PointInfo, ...]:
        """名前フィルター（* と ?）と Point Source フィルターで PI Point を検索する。"""
        with translate_errors():
            points = PIPoint.FindPIPoints(self._server, name_filter, source_filter, None)
            return tuple(convert.to_point_info(point) for point in points)

    @overload
    def current_value(self, tags: str) -> PointValue: ...
    @overload
    def current_value(self, tags: Tags) -> tuple[ValueResult, ...]: ...
    def current_value(self, tags: str | Tags) -> PointValue | tuple[ValueResult, ...]:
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
        self, tags: Tags, time: TimeInput, mode: RetrievalMode = ...
    ) -> tuple[ValueResult, ...]: ...
    def recorded_value(
        self, tags: str | Tags, time: TimeInput, mode: RetrievalMode = RetrievalMode.AUTO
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
        tags: Tags,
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
        tags: str | Tags,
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
            lambda points: points.RecordedValues(
                time_range,
                af_boundary,
                filter_expression,
                include_filtered,
                self._paging,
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
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> PointColumns: ...
    @overload
    def recorded_values_columns(
        self,
        tags: Tags,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = ...,
        max_count: int = ...,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ColumnsResult, ...]: ...
    def recorded_values_columns(
        self,
        tags: str | Tags,
        start: TimeInput,
        end: TimeInput,
        boundary: BoundaryType = BoundaryType.INSIDE,
        max_count: int = 0,
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        """期間内の記録値を列指向の連続配列（PointColumns）で返す。"""
        time_range = convert.to_af_time_range(start, end)
        af_boundary = convert.to_af_boundary_type(boundary)
        return self._columns(
            tags,
            lambda point: point.RecordedValues(
                time_range, af_boundary, filter_expression, include_filtered, max_count
            ),
            lambda points: points.RecordedValues(
                time_range,
                af_boundary,
                filter_expression,
                include_filtered,
                self._paging,
                max_count,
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
        tags: Tags,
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
        tags: str | Tags,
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
            lambda points: points.RecordedValuesByCount(
                af_start,
                count,
                forward,
                af_boundary,
                filter_expression,
                include_filtered,
                self._paging,
            ),
        )

    @overload
    def interpolated_value(self, tags: str, time: TimeInput) -> PointValue: ...
    @overload
    def interpolated_value(self, tags: Tags, time: TimeInput) -> tuple[ValueResult, ...]: ...
    def interpolated_value(
        self, tags: str | Tags, time: TimeInput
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
        tags: Tags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ValuesResult, ...]: ...
    def interpolated_values(
        self,
        tags: str | Tags,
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
            lambda points: points.InterpolatedValues(
                time_range, span, filter_expression, include_filtered, self._paging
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
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> PointColumns: ...
    @overload
    def interpolated_values_columns(
        self,
        tags: Tags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ColumnsResult, ...]: ...
    def interpolated_values_columns(
        self,
        tags: str | Tags,
        start: TimeInput,
        end: TimeInput,
        interval: IntervalInput,
        *,
        filter_expression: str | None = None,
        include_filtered: bool = False,
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        """期間内を一定間隔で内挿した値を列指向の連続配列（PointColumns）で返す。"""
        time_range = convert.to_af_time_range(start, end)
        span = convert.to_af_time_span(interval)
        return self._columns(
            tags,
            lambda point: point.InterpolatedValues(
                time_range, span, filter_expression, include_filtered
            ),
            lambda points: points.InterpolatedValues(
                time_range, span, filter_expression, include_filtered, self._paging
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
        tags: Tags,
        start: TimeInput,
        end: TimeInput,
        count: int,
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ValuesResult, ...]: ...
    def interpolated_values_by_count(
        self,
        tags: str | Tags,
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
            lambda points: points.InterpolatedValuesByCount(
                time_range, count, filter_expression, include_filtered, self._paging
            ),
        )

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
        tags: Tags,
        times: Sequence[TimeInput],
        *,
        filter_expression: str | None = ...,
        include_filtered: bool = ...,
    ) -> tuple[ValuesResult, ...]: ...
    def interpolated_values_at_times(
        self,
        tags: str | Tags,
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
            lambda points: points.InterpolatedValuesAtTimes(
                af_times, filter_expression, include_filtered, self._paging
            ),
        )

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
        tags: Tags,
        start: TimeInput,
        end: TimeInput,
        duration: IntervalInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
    ) -> tuple[SummariesResult, ...]: ...
    def summaries(
        self,
        tags: str | Tags,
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
        found = self._find_many(tags)
        results: list[SummariesResult] = []
        if found:
            with translate_errors():
                bulk = _point_list(found).Summaries(
                    time_range, span, af_types, af_basis, af_timestamp, self._paging
                )
                results = [_bulk_summaries(result) for result in bulk]
        return order_results(tags, results)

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
        tags: Tags,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = ...,
        timestamp: TimestampCalculation = ...,
    ) -> tuple[SummariesResult, ...]: ...
    def summary(
        self,
        tags: str | Tags,
        start: TimeInput,
        end: TimeInput,
        summary_types: Iterable[SummaryType],
        basis: CalculationBasis = CalculationBasis.TIME_WEIGHTED,
        timestamp: TimestampCalculation = TimestampCalculation.AUTO,
    ) -> PointSummaries | tuple[SummariesResult, ...]:
        """期間全体のサマリー。各種別の値は 1 件の列。

        一括版は疑似 AF SDK の対象範囲に PIPointList.Summary がないため、
        PI Point ごとに PIPoint.Summary を呼んで同じ形に揃える（リファレンスと異なる実装）。
        """
        time_range = convert.to_af_time_range(start, end)
        af_types = convert.to_af_summary_types(summary_types)
        af_basis = convert.to_af_calculation_basis(basis)
        af_timestamp = convert.to_af_timestamp_calculation(timestamp)

        def call(point: PIPoint) -> PointSummaries:
            result = point.Summary(time_range, af_types, af_basis, af_timestamp)
            return _to_summary(point.Name, result)

        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                return call(point)
        results: list[SummariesResult] = []
        for point in self._find_many(tags):
            try:
                with translate_errors():
                    results.append(call(point))
            except PointDataError as error:
                results.append(PointError(point.Name, PointErrorKind.DATA_ERROR, str(error)))
        return order_results(tags, results)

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
        tags: str | Tags,
        single: Callable[[PIPoint], AFValue],
        bulk: Callable[[PIPointList], AFListResults[PIPoint, AFValue]],
    ) -> PointValue | tuple[ValueResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                return PointValue(point.Name, convert.to_pi_value(single(point)))
        found = self._find_many(tags)
        results: list[ValueResult] = []
        if found:
            with translate_errors():
                list_results = bulk(_point_list(found))
                results = [_bulk_value(value) for value in list_results.Results]
        return order_results(tags, results)

    def _values(
        self,
        tags: str | Tags,
        single: Callable[[PIPoint], AFValues],
        bulk: Callable[[PIPointList], Iterable[AFValues]],
    ) -> PointValues | tuple[ValuesResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                values = single(point)
                return convert.to_point_values(point.Name, values)
        found = self._find_many(tags)
        results: list[ValuesResult] = []
        if found:
            with translate_errors():
                results = [_bulk_values(values) for values in bulk(_point_list(found))]
        return order_results(tags, results)

    def _columns(
        self,
        tags: str | Tags,
        single: Callable[[PIPoint], AFValues],
        bulk: Callable[[PIPointList], Iterable[AFValues]],
    ) -> PointColumns | tuple[ColumnsResult, ...]:
        if isinstance(tags, str):
            point = self._find_one(tags)
            with translate_errors():
                values = single(point)
                return convert.to_point_columns(point.Name, values)
        found = self._find_many(tags)
        results: list[ColumnsResult] = []
        if found:
            with translate_errors():
                results = [_bulk_columns(values) for values in bulk(_point_list(found))]
        return order_results(tags, results)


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
    groups = [pair.Value for pair in result]
    if not groups:
        raise InvalidArgumentError("empty summaries result")
    error = convert.wrapped_error(groups[0])
    if error is not None:
        return error
    return _to_summaries(convert.point_name(groups[0]), result)
