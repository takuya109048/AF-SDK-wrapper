"""PIClient の列指向ストリーミング・チャンク分割・カーソル継続・結合の内部実装。

公開 API は client.py（PIClient・ResolvedPoints）に置き、本モジュールは
adapters 層内部のプライベートヘルパーとして使う。
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from OSIsoft.AF.Asset import AFValue, AFValues
from OSIsoft.AF.Data import AFBoundaryType, AFSummaryTypes
from OSIsoft.AF.PI import PIPageType, PIPagingConfiguration, PIPoint, PIPointList
from OSIsoft.AF.Time import AFTime, AFTimeSpan
from System import TimeSpan
from System.Collections.Generic import Dictionary

from afsdk_wrapper.adapters import bridge, convert
from afsdk_wrapper.adapters.convert import IntervalInput, TimeInput
from afsdk_wrapper.adapters.errors import PointDataError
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
    PointSummaries,
    PointSummaryColumns,
    PointValue,
    SummariesResult,
    SummaryColumnsResult,
    SummaryType,
    ValueResult,
    ValuesResult,
    advance_chunk_cursor,
    check_interpolated_window,
    check_positive,
    check_summary_window,
    concat_point_columns,
    concat_point_summary_columns,
    order_results,
    plan_time_windows,
    point_columns_from_parts,
    point_summaries_from_parts,
    reverse_point_columns,
    slice_point_columns,
    utc_seconds,
)

_UTC_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_ASCII_LOWER = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "abcdefghijklmnopqrstuvwxyz",
)


class ResolvedPointsLike(Protocol):
    """ResolvedPoints が _streaming.py に提供する読み取り専用契約。"""

    @property
    def requested_tags(self) -> tuple[str, ...]: ...
    @property
    def found_tags(self) -> tuple[str, ...]: ...
    @property
    def _found_points(self) -> tuple[PIPoint, ...]: ...
    @property
    def _point_list(self) -> PIPointList: ...
    @property
    def _point_by_key(self) -> dict[str, PIPoint]: ...
    @property
    def _missing_errors(self) -> tuple[PointError, ...]: ...


def ascii_lower(value: str) -> str:
    """Rust の to_ascii_lowercase() と一致する ASCII 小文字化。"""
    return value.translate(_ASCII_LOWER)


def datetime_from_us(timestamp_us: int) -> datetime:
    """UTC エポックからのマイクロ秒をタイムゾーン付き UTC datetime に戻す。"""
    return _UTC_EPOCH + timedelta(microseconds=timestamp_us)


def datetime_to_us(dt: datetime) -> int:
    """UTC の datetime を UNIX エポックからの整数マイクロ秒にする。"""
    return (dt - _UTC_EPOCH) // timedelta(microseconds=1)


def point_list(points: Iterable[PIPoint]) -> PIPointList:
    """PIPointList を作る（Python の list を渡さず、1 件ずつ追加する）。"""
    result = PIPointList()
    for point in points:
        result.Add(point)
    return result


def check_max_concurrency(max_concurrency: int) -> None:
    """有界並列度 max_concurrency が 1..=MAX_CONCURRENCY の整数か検証する。"""
    check_positive("max_concurrency", max_concurrency)
    if max_concurrency > bridge.MAX_CONCURRENCY:
        raise InvalidArgumentError(f"max_concurrency must be at most {bridge.MAX_CONCURRENCY}")


def check_non_negative(name: str, value: int) -> None:
    """整数引数が 0 以上か検証する（bool は TypeError）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, not {type(value).__name__}")
    if value < 0:
        raise InvalidArgumentError(f"{name} must be non-negative")


def check_nonzero_span(name: str, interval: IntervalInput, span: AFTimeSpan) -> None:
    """間隔（timedelta または AFTimeSpan）がゼロでないことを検証する。"""
    if isinstance(interval, timedelta):
        if interval == timedelta(0):
            raise InvalidArgumentError(f"{name} must not be zero")
        return
    if (
        span.Years == 0
        and span.Months == 0
        and span.Days == 0
        and span.Hours == 0.0
        and span.Minutes == 0.0
        and span.Seconds == 0.0
        and span.Milliseconds == 0.0
    ):
        raise InvalidArgumentError(f"{name} must not be zero")


def check_times_sequence(times: Sequence[TimeInput]) -> None:
    """times 引数に単独の str / bytes が渡されていないことを検証する。"""
    if isinstance(times, str | bytes | bytearray):
        raise InvalidArgumentError(
            "times must be a sequence of timestamps, not a single str or bytes"
        )


def build_paging_config(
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


def resolve_time_bounds(start: TimeInput, end: TimeInput) -> tuple[datetime, datetime]:
    """start / end を UTC の datetime ペアに正規化する。"""
    if isinstance(start, datetime) and isinstance(end, datetime):
        utc_seconds(start)
        utc_seconds(end)
        return start.astimezone(UTC), end.astimezone(UTC)
    time_range = convert.to_af_time_range(start, end)
    return convert.to_datetime(time_range.StartTime), convert.to_datetime(time_range.EndTime)


@dataclass(frozen=True, slots=True)
class BulkPaging:
    """検証済みの一括取得のページング方法。

    make_config は一括呼び出しごとに新しい PIPagingConfiguration を作る（Error を呼び出しごとに
    分けるため）。parallel は C# ブリッジの有界並列取得に渡すページの種類・大きさ・
    タイムアウト秒で、並列取得を使わない場合は None。
    """

    make_config: Callable[[], PIPagingConfiguration]
    parallel: tuple[PIPageType, int, float] | None
    max_concurrency: int


@dataclass(frozen=True, slots=True)
class Retrieval[T]:
    """検証済みの取得要求。単一タグ・一括の取得を遅延イテレータで返す関数の組。

    公開メソッドは呼び出し時に引数とページング設定を検証して作る。iter_* はイテレータをそのまま
    返し、iter_ の付かないメソッドはイテレータを読み切って結合する。
    """

    single: Callable[[PIPoint], Iterator[T]]
    bulk: Callable[[ResolvedPointsLike], Iterator[T | PointError]]


def prepare_recorded_chunks(
    start: TimeInput,
    end: TimeInput,
    boundary: BoundaryType,
    window: timedelta | None,
    chunk_max_count: int | None,
    *,
    include_filtered: bool,
) -> tuple[tuple[tuple[datetime, datetime], ...], AFBoundaryType, bool]:
    """記録値チャンク分割の事前検査と時間窓計画。"""
    af_boundary = convert.to_af_boundary_type(boundary)
    if boundary is not BoundaryType.INSIDE:
        raise InvalidArgumentError("window and chunk_max_count require BoundaryType.INSIDE")
    if include_filtered:
        raise InvalidArgumentError(
            "window and chunk_max_count cannot be combined with include_filtered=True"
        )
    if chunk_max_count is not None:
        check_positive("chunk_max_count", chunk_max_count)
    start_dt, end_dt = resolve_time_bounds(start, end)
    windows = (
        plan_time_windows(start_dt, end_dt, window) if window is not None else ((start_dt, end_dt),)
    )
    return windows, af_boundary, start_dt > end_dt


def prepare_interpolated_chunks(
    start: TimeInput,
    end: TimeInput,
    interval: IntervalInput,
    window: timedelta,
    *,
    include_filtered: bool,
) -> tuple[tuple[tuple[datetime, datetime], ...], AFTimeSpan, bool]:
    """内挿値時間窓分割の事前検査（Rust の check_interpolated_window）・時間窓計画。"""
    if include_filtered:
        raise InvalidArgumentError("window cannot be combined with include_filtered=True")
    if isinstance(interval, str):
        raise InvalidArgumentError("window requires interval to be a timedelta for grid alignment")
    start_dt, end_dt = resolve_time_bounds(start, end)
    check_interpolated_window(start_dt, end_dt, interval, window)
    span = convert.to_af_time_span(interval)
    windows = plan_time_windows(start_dt, end_dt, window)
    return windows, span, start_dt > end_dt


def plan_summary_windows(
    start: TimeInput,
    end: TimeInput,
    duration: IntervalInput,
    window: timedelta,
    basis: CalculationBasis,
) -> tuple[tuple[datetime, datetime], ...]:
    """サマリーの時間窓分割の事前検査と時間窓計画（条件の検査は Rust の check_summary_window）。

    複数窓に分割した末尾の端数窓の幅が |duration| 未満の場合は、AF SDK が 1 区間も
    返さないため計画段階で省き不要な RPC と空チャンクを防ぐ。
    """
    if isinstance(duration, str):
        raise InvalidArgumentError(
            "window requires duration to be a timedelta for interval alignment"
        )
    start_dt, end_dt = resolve_time_bounds(start, end)
    min_last = check_summary_window(start_dt, end_dt, duration, window, basis)
    windows = plan_time_windows(start_dt, end_dt, window, min_last_window=min_last)
    abs_duration = duration if duration > timedelta(0) else -duration
    if len(windows) > 1:
        last_start, last_end = windows[-1]
        last_width = last_end - last_start if last_end >= last_start else last_start - last_end
        if last_width < abs_duration:
            windows = windows[:-1]
    return windows


def is_empty_columns(columns: PointColumns) -> bool:
    return len(columns) == 0


def is_empty_summary_columns(summary: PointSummaryColumns) -> bool:
    return all(len(col) == 0 for col in summary.summaries.values())


def empty_columns(point_name: str) -> PointColumns:
    return point_columns_from_parts(point_name, (), (), ())


def empty_summary_columns(
    point_name: str, requested_types: tuple[SummaryType, ...]
) -> PointSummaryColumns:
    empty = empty_columns(point_name)
    return PointSummaryColumns(
        point_name, {summary_type: empty for summary_type in requested_types}
    )


def run_bulk[T](retrieval: Retrieval[T], resolved: ResolvedPointsLike) -> Iterator[T | PointError]:
    """見つかった PI Point がなければ一括呼び出しをせず、欠損タグのエラーだけを返す。"""
    if not resolved._found_points:
        return iter(resolved._missing_errors)
    return retrieval.bulk(resolved)


@contextmanager
def _closing_iter[T](iterator: Iterator[T]) -> Iterator[Iterator[T]]:
    """イテレータが close() を持つ場合（ジェネレーター等）、終了・例外時に確実に閉じる。"""
    try:
        yield iterator
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            close()


def chain_missing[T](
    results: Iterator[T], missing_errors: tuple[PointError, ...]
) -> Iterator[T | PointError]:
    with _closing_iter(results):
        yield from results
    yield from missing_errors


def _active_point_list(resolved: ResolvedPointsLike, failed_keys: set[str]) -> PIPointList | None:
    if not failed_keys:
        return resolved._point_list
    remaining = [
        point for point in resolved._found_points if ascii_lower(point.Name) not in failed_keys
    ]
    if not remaining:
        return None
    return point_list(remaining)


def iter_single_requests[P, T](
    params: Iterable[P],
    request: Callable[[P], T],
    *,
    skip_empty: Callable[[T], bool] | None = None,
) -> Iterator[T]:
    """単一タグの要求を順に呼び、変換した結果を返す（.NET の例外はドメイン例外にする）。"""
    for param in params:
        with translate_errors():
            result = request(param)
        if skip_empty is not None and skip_empty(result):
            continue
        yield result


def iter_single_parallel[T](
    open_parallel: Callable[[], Generator[tuple[int, T | PointError], None, None] | None],
    fallback_serial: Callable[[], Iterator[T]],
    *,
    skip_empty: Callable[[T], bool] | None = None,
) -> Iterator[T]:
    """単一タグの並列ストリームを遅延起動して返す。取得不能時は直列へフォールバックする。"""
    with translate_errors():
        stream = open_parallel()
    if stream is None:
        with _closing_iter(fallback_serial()) as fallback:
            yield from fallback
        return
    with translate_errors(), _closing_iter(stream):
        for _, item in stream:
            if isinstance(item, PointError):
                raise PointDataError(item.message)
            if skip_empty is not None and skip_empty(item):
                continue
            yield item


def iter_bulk_requests[P, S, T: (PointColumns, PointSummaryColumns)](
    resolved: ResolvedPointsLike,
    params: Sequence[P],
    request: Callable[[PIPointList, P, PIPagingConfiguration], S],
    convert_stream: Callable[[S, PIPagingConfiguration], Iterator[T | PointError]],
    make_paging: Callable[[], PIPagingConfiguration],
    *,
    skip_empty: Callable[[T], bool] | None = None,
) -> Iterator[T | PointError]:
    """要求ごとに新しい PIPagingConfiguration で一括呼び出しを行い、結果を順に返す。

    複数要求（多窓・時刻チャンク）で DATA_ERROR になったタグは最初の 1 回だけ返し、
    以降の要求の PIPointList から除外する。
    """
    failed_keys: set[str] = set()
    active_points: PIPointList = resolved._point_list
    last_failed_count = 0
    for param in params:
        if len(failed_keys) != last_failed_count:
            next_points = _active_point_list(resolved, failed_keys)
            last_failed_count = len(failed_keys)
            if next_points is None:
                return
            active_points = next_points
        paging = make_paging()
        with translate_errors(paging):
            stream = request(active_points, param, paging)
        with _closing_iter(convert_stream(stream, paging)) as converted:
            for item in converted:
                if isinstance(item, PointError):
                    key = ascii_lower(item.point_name)
                    if key not in failed_keys:
                        failed_keys.add(key)
                        yield item
                    continue
                key = ascii_lower(item.point_name)
                if key in failed_keys:
                    continue
                if skip_empty is not None and skip_empty(item):
                    continue
                yield item


def iter_parallel_non_windowed[T: (PointColumns, PointSummaryColumns)](
    open_parallel: Callable[[], Generator[tuple[int, T | PointError], None, None] | None],
    missing_errors: tuple[PointError, ...],
    fallback_serial: Callable[[], Iterator[T | PointError]],
    *,
    skip_empty: Callable[[T], bool] | None = None,
) -> Iterator[T | PointError]:
    """並列ストリームを遅延起動・消費し、末尾に欠損タグエラーを返す。

    並列ブリッジが利用できなくなっていた場合は直列フォールバックへ切り替える。
    複数窓・複数チャンクで同一タグの DATA_ERROR が重複した場合は最初の 1 回だけ返す。
    """
    with translate_errors():
        stream = open_parallel()
    if stream is None:
        with _closing_iter(fallback_serial()) as fallback:
            yield from fallback
        return
    failed_keys: set[str] = set()
    with translate_errors(), _closing_iter(stream):
        for _, item in stream:
            if isinstance(item, PointError):
                key = ascii_lower(item.point_name)
                if key not in failed_keys:
                    failed_keys.add(key)
                    yield item
                continue
            key = ascii_lower(item.point_name)
            if key in failed_keys:
                continue
            if skip_empty is not None and skip_empty(item):
                continue
            yield item
    yield from missing_errors


def iter_by_count_pages(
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
    """RecordedValuesByCount を chunk_max_count 件以下の要求に分け、合計 remaining 件まで返す。"""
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
        cursor = convert.to_af_time(datetime_from_us(boundary.timestamp_us))


def iter_bulk_by_count_chunked(
    resolved: ResolvedPointsLike,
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
    with _closing_iter(first_pages):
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
        point = resolved._point_by_key[ascii_lower(name)]
        try:
            with _closing_iter(
                iter_by_count_pages(
                    point,
                    name,
                    convert.to_af_time(datetime_from_us(boundary.timestamp_us)),
                    boundary,
                    remaining,
                    forward=forward,
                    af_boundary=af_boundary,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                )
            ) as pages:
                yield from pages
        except PointDataError as error:
            yield PointError(name, PointErrorKind.DATA_ERROR, str(error))
    yield from resolved._missing_errors


def iter_stream_columns(
    stream: Iterable[AFValues],
    paging: PIPagingConfiguration,
) -> Iterator[ColumnsResult]:
    """AFValues ストリームを CSR バッチブリッジ優先で列指向結果へ変換する。"""
    with translate_errors(paging):
        batched = bridge.iter_batch_stream_results(stream)
        if batched is not None:
            with _closing_iter(batched):
                yield from batched
            return
        for values in stream:
            yield bulk_columns(values)


def iter_summaries_stream(
    stream: Iterable[Dictionary[AFSummaryTypes, AFValues]],
    paging: PIPagingConfiguration,
) -> Iterator[SummaryColumnsResult]:
    """PIPointList.Summaries の結果を CSR バッチブリッジ優先で列指向の結果へ変換する。"""
    with translate_errors(paging):
        batched = bridge.iter_summaries_batch_stream_results(stream)
        if batched is not None:
            with _closing_iter(batched):
                yield from batched
            return
        for result in stream:
            yield bulk_summaries_columns(result)


def iter_summary_stream(
    stream: Iterable[Dictionary[AFSummaryTypes, AFValue]],
    paging: PIPagingConfiguration,
) -> Iterator[SummaryColumnsResult]:
    """PIPointList.Summary の結果を CSR バッチブリッジ優先で列指向の結果へ変換する。"""
    with translate_errors(paging):
        batched = bridge.iter_summary_batch_stream_results(stream)
        if batched is not None:
            with _closing_iter(batched):
                yield from batched
            return
        for result in stream:
            yield bulk_summary_columns(result)


def _fetch_point_cursor_page(
    point: PIPoint,
    point_name: str,
    cursor_start: datetime,
    w_end: datetime,
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    req_max_count: int,
    filter_expression: str | None,
) -> PointColumns:
    """単一 PIPoint から 1 チャンク分を取得する。

    降順かつ cursor_start == w_end の最終終端では AFTimeRange(T, T) が昇順扱いになるため、
    RecordedValues(AFTimeRange(T, T), ...) で T ちょうどの値だけを取得し（過去スキャンを
    回避）、Rust の reverse_point_columns で降順化する。
    """
    af_range = convert.to_af_time_range(cursor_start, w_end)
    with translate_errors():
        values = point.RecordedValues(
            af_range, af_boundary, filter_expression, False, req_max_count
        )
        columns = convert.to_point_columns(point_name, values)
    if descending and cursor_start == w_end and len(columns) > 1:
        return reverse_point_columns(columns)
    return columns


def iter_single_recorded_chunked(
    point: PIPoint,
    windows: tuple[tuple[datetime, datetime], ...],
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    chunk_max_count: int | None,
    filter_expression: str | None,
) -> Iterator[PointColumns]:
    boundary_state: CursorBoundary | None = None
    req_max_count = 0 if chunk_max_count is None else chunk_max_count
    last_index = len(windows) - 1
    for w_index, (w_start, w_end) in enumerate(windows):
        has_next_window = w_index < last_index
        w_end_us = datetime_to_us(w_end)
        cursor_start = w_start
        while True:
            columns = _fetch_point_cursor_page(
                point,
                point.Name,
                cursor_start,
                w_end,
                af_boundary,
                descending=descending,
                req_max_count=req_max_count,
                filter_expression=filter_expression,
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
                break
            cursor_start = datetime_from_us(step.next_boundary.timestamp_us)


def _drain_point_cursor(
    point: PIPoint,
    point_name: str,
    w_end: datetime,
    w_end_us: int,
    has_next_window: bool,
    af_boundary: AFBoundaryType,
    boundaries: dict[str, CursorBoundary],
    failed_keys: set[str],
    *,
    descending: bool,
    chunk_max_count: int,
    filter_expression: str | None,
) -> Iterator[ColumnsResult]:
    key = ascii_lower(point_name)
    while True:
        prev = boundaries.get(key)
        if prev is None or key in failed_keys:
            return
        if has_next_window and prev.timestamp_us == w_end_us:
            return
        try:
            columns = _fetch_point_cursor_page(
                point,
                point_name,
                datetime_from_us(prev.timestamp_us),
                w_end,
                af_boundary,
                descending=descending,
                req_max_count=chunk_max_count,
                filter_expression=filter_expression,
            )
        except PointDataError as error:
            failed_keys.add(key)
            yield PointError(point_name, PointErrorKind.DATA_ERROR, str(error))
            return
        step = advance_chunk_cursor(
            columns.timestamps_us,
            prev,
            descending=descending,
            max_count=chunk_max_count,
        )
        if step.next_boundary is not None:
            boundaries[key] = step.next_boundary
        trimmed = slice_point_columns(columns, step.skip_count)
        if len(trimmed) > 0:
            yield trimmed
        if not step.has_more:
            return


def iter_single_recorded_parallel(
    point: PIPoint,
    windows: tuple[tuple[datetime, datetime], ...],
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    chunk_max_count: int | None,
    filter_expression: str | None,
    parallel: tuple[PIPageType, int, float],
    max_concurrency: int,
    fallback_serial: Callable[[], Iterator[PointColumns]],
) -> Iterator[PointColumns]:
    req_max_count = 0 if chunk_max_count is None else chunk_max_count
    last_index = len(windows) - 1
    af_ranges = convert.to_af_time_range_list(
        convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows
    )
    with translate_errors():
        stream = bridge.iter_parallel_recorded(
            point_list((point,)),
            af_ranges,
            af_boundary,
            filter_expression,
            False,
            req_max_count,
            *parallel,
            max_concurrency,
        )
    if stream is None:
        with _closing_iter(fallback_serial()) as fallback:
            yield from fallback
        return
    boundaries: dict[str, CursorBoundary] = {}
    failed_keys: set[str] = set()
    with translate_errors(), _closing_iter(stream):
        for w_index, result in stream:
            if isinstance(result, PointError):
                raise PointDataError(result.message)
            has_next_window = w_index < last_index
            _, w_end = windows[w_index]
            w_end_us = datetime_to_us(w_end)
            name = result.point_name
            key = ascii_lower(name)
            step = advance_chunk_cursor(
                result.timestamps_us,
                boundaries.get(key),
                descending=descending,
                max_count=chunk_max_count,
            )
            if step.next_boundary is not None:
                boundaries[key] = step.next_boundary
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
                with _closing_iter(
                    _drain_point_cursor(
                        point,
                        name,
                        w_end,
                        w_end_us,
                        has_next_window,
                        af_boundary,
                        boundaries,
                        failed_keys,
                        descending=descending,
                        chunk_max_count=chunk_max_count,
                        filter_expression=filter_expression,
                    )
                ) as drained:
                    for item in drained:
                        if isinstance(item, PointError):
                            raise PointDataError(item.message)
                        yield item


def iter_bulk_recorded_parallel(
    resolved: ResolvedPointsLike,
    windows: tuple[tuple[datetime, datetime], ...],
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    chunk_max_count: int | None,
    filter_expression: str | None,
    parallel: tuple[PIPageType, int, float],
    max_concurrency: int,
    fallback_serial: Callable[[], Iterator[ColumnsResult]],
) -> Iterator[ColumnsResult]:
    if not resolved._found_points:
        yield from resolved._missing_errors
        return
    req_max_count = 0 if chunk_max_count is None else chunk_max_count
    last_index = len(windows) - 1
    af_ranges = convert.to_af_time_range_list(
        convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows
    )
    with translate_errors():
        stream = bridge.iter_parallel_recorded(
            resolved._point_list,
            af_ranges,
            af_boundary,
            filter_expression,
            False,
            req_max_count,
            *parallel,
            max_concurrency,
        )
    if stream is None:
        with _closing_iter(fallback_serial()) as fallback:
            yield from fallback
        return
    boundaries: dict[str, CursorBoundary] = {}
    failed_keys: set[str] = set()
    active_window: int | None = None
    overflow_names: list[str] = []

    def drain_window(w_idx: int) -> Iterator[ColumnsResult]:
        if chunk_max_count is None or not overflow_names:
            overflow_names.clear()
            return
        has_next = w_idx < last_index
        _, end_dt = windows[w_idx]
        end_us = datetime_to_us(end_dt)
        pending = list(overflow_names)
        overflow_names.clear()
        for tag_name in pending:
            key = ascii_lower(tag_name)
            if key in failed_keys:
                continue
            point = resolved._point_by_key[key]
            with _closing_iter(
                _drain_point_cursor(
                    point,
                    tag_name,
                    end_dt,
                    end_us,
                    has_next,
                    af_boundary,
                    boundaries,
                    failed_keys,
                    descending=descending,
                    chunk_max_count=chunk_max_count,
                    filter_expression=filter_expression,
                )
            ) as drained:
                yield from drained

    with translate_errors(), _closing_iter(stream):
        for w_index, result in stream:
            if active_window is not None and w_index != active_window:
                yield from drain_window(active_window)
            active_window = w_index
            if isinstance(result, PointError):
                key = ascii_lower(result.point_name)
                if key not in failed_keys:
                    failed_keys.add(key)
                    yield result
                continue
            name = result.point_name
            key = ascii_lower(name)
            if key in failed_keys:
                continue
            has_next_window = w_index < last_index
            _, w_end = windows[w_index]
            w_end_us = datetime_to_us(w_end)
            step = advance_chunk_cursor(
                result.timestamps_us,
                boundaries.get(key),
                descending=descending,
                max_count=chunk_max_count,
            )
            if step.next_boundary is not None:
                boundaries[key] = step.next_boundary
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


def iter_bulk_recorded_chunked(
    resolved: ResolvedPointsLike,
    windows: tuple[tuple[datetime, datetime], ...],
    af_boundary: AFBoundaryType,
    *,
    descending: bool,
    chunk_max_count: int | None,
    filter_expression: str | None,
    make_paging: Callable[[], PIPagingConfiguration],
) -> Iterator[ColumnsResult]:
    if resolved._found_points:
        boundaries: dict[str, CursorBoundary] = {}
        failed_keys: set[str] = set()
        active_points: PIPointList = resolved._point_list
        last_failed_count = 0
        req_max_count = 0 if chunk_max_count is None else chunk_max_count
        last_index = len(windows) - 1
        for w_index, (w_start, w_end) in enumerate(windows):
            if len(failed_keys) != last_failed_count:
                next_points = _active_point_list(resolved, failed_keys)
                last_failed_count = len(failed_keys)
                if next_points is None:
                    break
                active_points = next_points
            has_next_window = w_index < last_index
            w_end_us = datetime_to_us(w_end)
            af_range = convert.to_af_time_range(w_start, w_end)
            paging = make_paging()
            overflow_names: list[str] = []
            with translate_errors(paging):
                stream = active_points.RecordedValues(
                    af_range,
                    af_boundary,
                    filter_expression,
                    False,
                    paging,
                    req_max_count,
                )
            with _closing_iter(iter_stream_columns(stream, paging)) as page_stream:
                for result in page_stream:
                    if isinstance(result, PointError):
                        key = ascii_lower(result.point_name)
                        if key not in failed_keys:
                            failed_keys.add(key)
                            yield result
                        continue
                    name = result.point_name
                    key = ascii_lower(name)
                    if key in failed_keys:
                        continue
                    step = advance_chunk_cursor(
                        result.timestamps_us,
                        boundaries.get(key),
                        descending=descending,
                        max_count=chunk_max_count,
                    )
                    if step.next_boundary is not None:
                        boundaries[key] = step.next_boundary
                    trimmed = slice_point_columns(result, step.skip_count)
                    if len(trimmed) > 0:
                        yield trimmed
                    if step.has_more and not (
                        has_next_window
                        and step.next_boundary is not None
                        and step.next_boundary.timestamp_us == w_end_us
                    ):
                        overflow_names.append(name)
            if chunk_max_count is not None:
                for name in overflow_names:
                    key = ascii_lower(name)
                    if key in failed_keys:
                        continue
                    point = resolved._point_by_key[key]
                    with _closing_iter(
                        _drain_point_cursor(
                            point,
                            name,
                            w_end,
                            w_end_us,
                            has_next_window,
                            af_boundary,
                            boundaries,
                            failed_keys,
                            descending=descending,
                            chunk_max_count=chunk_max_count,
                            filter_expression=filter_expression,
                        )
                    ) as drained:
                        yield from drained
    yield from resolved._missing_errors


def iter_single_interpolated_chunked(
    point: PIPoint,
    windows: tuple[tuple[datetime, datetime], ...],
    span: AFTimeSpan,
    *,
    descending: bool,
    filter_expression: str | None,
) -> Iterator[PointColumns]:
    boundary_state: CursorBoundary | None = None
    for w_start, w_end in windows:
        af_range = convert.to_af_time_range(w_start, w_end)
        with translate_errors():
            values = point.InterpolatedValues(af_range, span, filter_expression, False)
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


def iter_single_interpolated_parallel(
    point: PIPoint,
    windows: tuple[tuple[datetime, datetime], ...],
    span: AFTimeSpan,
    *,
    descending: bool,
    filter_expression: str | None,
    parallel: tuple[PIPageType, int, float],
    max_concurrency: int,
    fallback_serial: Callable[[], Iterator[PointColumns]],
) -> Iterator[PointColumns]:
    af_ranges = convert.to_af_time_range_list(
        convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows
    )
    with translate_errors():
        stream = bridge.iter_parallel_interpolated(
            point_list((point,)),
            af_ranges,
            span,
            filter_expression,
            False,
            *parallel,
            max_concurrency,
        )
    if stream is None:
        with _closing_iter(fallback_serial()) as fallback:
            yield from fallback
        return
    boundary_state: CursorBoundary | None = None
    with translate_errors(), _closing_iter(stream):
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


def iter_bulk_interpolated_parallel(
    resolved: ResolvedPointsLike,
    windows: tuple[tuple[datetime, datetime], ...],
    span: AFTimeSpan,
    *,
    descending: bool,
    filter_expression: str | None,
    parallel: tuple[PIPageType, int, float],
    max_concurrency: int,
    fallback_serial: Callable[[], Iterator[ColumnsResult]],
) -> Iterator[ColumnsResult]:
    if not resolved._found_points:
        yield from resolved._missing_errors
        return
    af_ranges = convert.to_af_time_range_list(
        convert.to_af_time_range(w_start, w_end) for w_start, w_end in windows
    )
    with translate_errors():
        stream = bridge.iter_parallel_interpolated(
            resolved._point_list,
            af_ranges,
            span,
            filter_expression,
            False,
            *parallel,
            max_concurrency,
        )
    if stream is None:
        with _closing_iter(fallback_serial()) as fallback:
            yield from fallback
        return
    boundaries: dict[str, CursorBoundary] = {}
    failed_keys: set[str] = set()
    with translate_errors(), _closing_iter(stream):
        for _, result in stream:
            if isinstance(result, PointError):
                key = ascii_lower(result.point_name)
                if key not in failed_keys:
                    failed_keys.add(key)
                    yield result
                continue
            name = result.point_name
            key = ascii_lower(name)
            if key in failed_keys:
                continue
            step = advance_chunk_cursor(
                result.timestamps_us,
                boundaries.get(key),
                descending=descending,
                max_count=None,
            )
            if step.next_boundary is not None:
                boundaries[key] = step.next_boundary
            trimmed = slice_point_columns(result, step.skip_count)
            if len(trimmed) > 0:
                yield trimmed
    yield from resolved._missing_errors


def iter_bulk_interpolated_chunked(
    resolved: ResolvedPointsLike,
    windows: tuple[tuple[datetime, datetime], ...],
    span: AFTimeSpan,
    *,
    descending: bool,
    filter_expression: str | None,
    make_paging: Callable[[], PIPagingConfiguration],
) -> Iterator[ColumnsResult]:
    if resolved._found_points:
        boundaries: dict[str, CursorBoundary] = {}
        failed_keys: set[str] = set()
        active_points: PIPointList = resolved._point_list
        last_failed_count = 0
        for w_start, w_end in windows:
            if len(failed_keys) != last_failed_count:
                next_points = _active_point_list(resolved, failed_keys)
                last_failed_count = len(failed_keys)
                if next_points is None:
                    break
                active_points = next_points
            af_range = convert.to_af_time_range(w_start, w_end)
            paging = make_paging()
            with translate_errors(paging):
                stream = active_points.InterpolatedValues(
                    af_range, span, filter_expression, False, paging
                )
            with _closing_iter(iter_stream_columns(stream, paging)) as page_stream:
                for result in page_stream:
                    if isinstance(result, PointError):
                        key = ascii_lower(result.point_name)
                        if key not in failed_keys:
                            failed_keys.add(key)
                            yield result
                        continue
                    name = result.point_name
                    key = ascii_lower(name)
                    if key in failed_keys:
                        continue
                    step = advance_chunk_cursor(
                        result.timestamps_us,
                        boundaries.get(key),
                        descending=descending,
                        max_count=None,
                    )
                    if step.next_boundary is not None:
                        boundaries[key] = step.next_boundary
                    trimmed = slice_point_columns(result, step.skip_count)
                    if len(trimmed) > 0:
                        yield trimmed
    yield from resolved._missing_errors


def collect_single_columns(point_name: str, chunks: Iterator[PointColumns]) -> PointColumns:
    with _closing_iter(chunks):
        collected = list(chunks)
    if not collected:
        return empty_columns(point_name)
    if len(collected) == 1:
        return collected[0]
    return concat_point_columns(collected)


def collect_single_summaries(
    point_name: str,
    chunks: Iterator[PointSummaryColumns],
    empty: Callable[[str], PointSummaryColumns],
) -> PointSummaryColumns:
    with _closing_iter(chunks):
        collected = list(chunks)
    if not collected:
        return empty(point_name)
    if len(collected) == 1:
        return collected[0]
    return concat_point_summary_columns(collected)


def collect_bulk_columns(
    resolved: ResolvedPointsLike, stream: Iterator[ColumnsResult]
) -> tuple[ColumnsResult, ...]:
    return collect_bulk(resolved, stream, concat_point_columns, empty_columns)


def collect_bulk[T: (PointColumns, PointSummaryColumns)](
    resolved: ResolvedPointsLike,
    stream: Iterator[T | PointError],
    concat: Callable[[list[T]], T],
    empty: Callable[[str], T],
) -> tuple[T | PointError, ...]:
    """一括のチャンク列をタグごとに結合し、要求の順に並べる。データエラーのタグはエラーにする。

    タグ名の照合は ASCII 小文字（ascii_lower）で行う。
    """
    chunks_by_key: dict[str, list[T]] = {}
    errors_by_key: dict[str, PointError] = {}
    with _closing_iter(stream):
        for item in stream:
            if isinstance(item, PointError):
                key = ascii_lower(item.point_name)
                if item.kind is PointErrorKind.DATA_ERROR and key not in errors_by_key:
                    errors_by_key[key] = item
                    chunks_by_key.pop(key, None)
                continue
            key = ascii_lower(item.point_name)
            if key in errors_by_key:
                continue
            chunks_by_key.setdefault(key, []).append(item)

    assembled: list[T | PointError] = []
    for name in resolved.found_tags:
        key = ascii_lower(name)
        if key in errors_by_key:
            assembled.append(errors_by_key[key])
        else:
            tag_chunks = chunks_by_key.get(key)
            if not tag_chunks:
                assembled.append(empty(name))
            elif len(tag_chunks) == 1:
                assembled.append(tag_chunks[0])
            else:
                assembled.append(concat(tag_chunks))
    return order_results(resolved.requested_tags, assembled)


def bulk_value(value: AFValue) -> ValueResult:
    error = convert.wrapped_value_error(value)
    if error is not None:
        return error
    return PointValue(convert.value_point_name(value), convert.to_pi_value(value))


def bulk_values(values: AFValues) -> ValuesResult:
    error = convert.wrapped_error(values)
    if error is not None:
        return error
    return convert.to_point_values(convert.point_name(values), values)


def bulk_columns(values: AFValues) -> ColumnsResult:
    error = convert.wrapped_error(values)
    if error is not None:
        return error
    return convert.to_point_columns(convert.point_name(values), values)


def to_summaries(name: str, result: Dictionary[AFSummaryTypes, AFValues]) -> PointSummaries:
    keys: list[int] = []
    groups: list[tuple[PIValue, ...]] = []
    for pair in result:
        keys.append(convert.enum_value(pair.Key))
        groups.append(convert.to_pi_values(pair.Value))
    return point_summaries_from_parts(name, keys, groups)


def to_summary(name: str, result: Dictionary[AFSummaryTypes, AFValue]) -> PointSummaries:
    keys: list[int] = []
    groups: list[tuple[PIValue, ...]] = []
    for pair in result:
        keys.append(convert.enum_value(pair.Key))
        groups.append((convert.to_pi_value(pair.Value),))
    return point_summaries_from_parts(name, keys, groups)


def bulk_summaries(result: Dictionary[AFSummaryTypes, AFValues]) -> SummariesResult:
    error = convert.summaries_error(result)
    if error is not None:
        return error
    return to_summaries(convert.summaries_point_name(result), result)


def bulk_summary(result: Dictionary[AFSummaryTypes, AFValue]) -> SummariesResult:
    error = convert.summary_error(result)
    if error is not None:
        return error
    return to_summary(convert.summary_point_name(result), result)


def bulk_summaries_columns(result: Dictionary[AFSummaryTypes, AFValues]) -> SummaryColumnsResult:
    error = convert.summaries_error(result)
    if error is not None:
        return error
    return convert.to_point_summary_columns(convert.summaries_point_name(result), result)


def bulk_summary_columns(result: Dictionary[AFSummaryTypes, AFValue]) -> SummaryColumnsResult:
    error = convert.summary_error(result)
    if error is not None:
        return error
    return convert.summary_to_point_summary_columns(convert.summary_point_name(result), result)
