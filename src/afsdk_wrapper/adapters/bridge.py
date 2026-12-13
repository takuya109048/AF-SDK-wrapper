"""オプションの C# ブリッジ DLL（AfsdkWrapper.Bridge.dll）の読み込みと高速列抽出・並列連携。

本物の AF SDK 環境で環境変数 AFSDK_BRIDGE_DLL（または明示パス）が指定されている場合に
読み込みを試み、未導入・読み込み失敗時はエラーにせず既存の Python ループ・直列実行へ
透過フォールバックする。
"""

from __future__ import annotations

import ctypes
import importlib
import os
import sys
from collections.abc import Buffer, Callable, Generator, Iterable
from pathlib import Path
from typing import Protocol, cast

from afsdk_wrapper.core import (
    ColumnsResult,
    PointColumns,
    PointError,
    PointErrorKind,
    PointSummaryColumns,
    SummaryColumnsResult,
    point_columns_batch_from_buffers,
    point_columns_from_buffers,
    point_summary_columns_batch_from_buffers,
)

BRIDGE_DLL_ENV = "AFSDK_BRIDGE_DLL"
"""オプションの C# ブリッジ DLL（AfsdkWrapper.Bridge.dll）のパスを指定する環境変数。"""

MAX_CONCURRENCY = 64
"""有界並列取得（ParallelBatchFetcher）で許容する最大並列度。"""

DEFAULT_BATCH_MAX_TAGS = 256
"""CSR 複数タグ一括パック（BatchColumnReader / ParallelBatchFetcher）の既定最大タグ数。"""

DEFAULT_BATCH_MAX_EVENTS = 250_000
"""CSR 複数タグ一括パックの既定最大イベント数（約 4.5 MB 相当でメモリを一定に保つ）。"""

_BRIDGE_MODULE = "AfsdkWrapper.Bridge"


class ColumnPackResultProtocol(Protocol):
    """AfsdkWrapper.Bridge.ColumnPackResult が提供する読み取り専用プロパティ契約。"""

    @property
    def Count(self) -> int: ...
    @property
    def TimestampsUsBytes(self) -> Buffer | Iterable[int]: ...
    @property
    def ValuesBytes(self) -> Buffer | Iterable[int]: ...
    @property
    def QualitiesBytes(self) -> Buffer | Iterable[int]: ...
    @property
    def FlagsBytes(self) -> Buffer | Iterable[int]: ...


class BatchColumnPackResultProtocol(Protocol):
    """AfsdkWrapper.Bridge.BatchColumnPackResult が提供する CSR バッチ契約。"""

    @property
    def WindowIndex(self) -> int: ...
    @property
    def TagCount(self) -> int: ...
    @property
    def TotalEventCount(self) -> int: ...
    @property
    def PointNames(self) -> Iterable[str]: ...
    @property
    def OffsetsBytes(self) -> Buffer | Iterable[int]: ...
    @property
    def TimestampsUsBytes(self) -> Buffer | Iterable[int]: ...
    @property
    def ValuesBytes(self) -> Buffer | Iterable[int]: ...
    @property
    def QualitiesBytes(self) -> Buffer | Iterable[int]: ...
    @property
    def FlagsBytes(self) -> Buffer | Iterable[int]: ...
    @property
    def ErrorPointNames(self) -> Iterable[str]: ...
    @property
    def ErrorMessages(self) -> Iterable[str]: ...


class BatchReaderProtocol(Protocol):
    """BatchColumnReader / ParallelBatchReader の共通リーダー契約。"""

    def ReadNextBatch(self) -> BatchColumnPackResultProtocol | None: ...
    def Dispose(self) -> None: ...


class ParallelFetcherProtocol(Protocol):
    """AfsdkWrapper.Bridge.ParallelBatchFetcher の静的メソッド契約。"""

    def OpenRecordedParallel(
        self,
        points: object,
        time_ranges: object,
        boundary_type: object,
        filter_expression: str | None,
        include_filtered_values: bool,
        max_count: int,
        page_type: object,
        page_size: int,
        operation_timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol: ...

    def OpenInterpolatedParallel(
        self,
        points: object,
        time_ranges: object,
        interval: object,
        filter_expression: str | None,
        include_filtered_values: bool,
        page_type: object,
        page_size: int,
        operation_timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol: ...

    def OpenPlotParallel(
        self,
        points: object,
        time_ranges: object,
        intervals: int,
        page_type: object,
        page_size: int,
        operation_timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol: ...


ColumnExtractorFn = Callable[[object], ColumnPackResultProtocol]
"""AFValues を受け取り 4 本の連続バイト列パックを返す C# 静的メソッドの型。"""

BatchStreamOpenerFn = Callable[[object, int, int], BatchReaderProtocol]
"""IEnumerable<AFValues>（サマリーは IEnumerable<IDictionary<...>>）から CSR バッチリーダーを開く
C# 静的メソッドの型。"""

PARALLEL_RECORDED = "OpenRecordedParallel"
PARALLEL_INTERPOLATED = "OpenInterpolatedParallel"
PARALLEL_PLOT = "OpenPlotParallel"
PARALLEL_SUMMARIES = "OpenSummariesParallel"
PARALLEL_SUMMARY = "OpenSummaryParallel"
PARALLEL_RECORDED_BY_COUNT = "OpenRecordedByCountParallel"
PARALLEL_INTERPOLATED_BY_COUNT = "OpenInterpolatedByCountParallel"
PARALLEL_INTERPOLATED_AT_TIMES = "OpenInterpolatedAtTimesParallel"
"""ParallelBatchFetcher のメソッド名（Step 5 の 5 メソッドは旧版の DLL にはない）。"""

_extractor: ColumnExtractorFn | None = None
_batch_stream_opener: BatchStreamOpenerFn | None = None
_summaries_stream_opener: BatchStreamOpenerFn | None = None
_summary_stream_opener: BatchStreamOpenerFn | None = None
_parallel_fetcher: ParallelFetcherProtocol | None = None


def is_bridge_loaded() -> bool:
    """オプションの C# ブリッジ DLL が現在有効かどうかを返す。"""
    return _extractor is not None


def is_batch_bridge_loaded() -> bool:
    """CSR 複数タグ一括パック（OpenBatchStream）が利用可能かどうかを返す。"""
    return _batch_stream_opener is not None


def is_parallel_bridge_loaded() -> bool:
    """C# 側有界並列取得パイプライン（ParallelBatchFetcher）が利用可能かどうかを返す。"""
    return _parallel_fetcher is not None


def supports_parallel(method_name: str) -> bool:
    """ParallelBatchFetcher が指定したメソッド（PARALLEL_* の名前）を持つかどうかを返す。

    Step 5 で加えたメソッドは旧版の DLL にないため、メソッドごとに確かめて
    ないものだけ直列の経路へフォールバックする。
    """
    fetcher = _parallel_fetcher
    return fetcher is not None and callable(getattr(fetcher, method_name, None))


def get_column_extractor() -> ColumnExtractorFn | None:
    """読み込み済みの ColumnExtractor.ExtractColumns 関数（未読み込み時は None）。"""
    return _extractor


def set_column_extractor(extractor: ColumnExtractorFn | None) -> None:
    """単一タグ抽出関数を差し替える（主にテスト・初期化解除用）。"""
    global _extractor
    _extractor = extractor


def get_batch_stream_opener() -> BatchStreamOpenerFn | None:
    """読み込み済みの ColumnExtractor.OpenBatchStream 関数（未読み込み時は None）。"""
    return _batch_stream_opener


def set_batch_stream_opener(opener: BatchStreamOpenerFn | None) -> None:
    """CSR バッチリーダー生成関数を差し替える（主にテスト・初期化解除用）。"""
    global _batch_stream_opener
    _batch_stream_opener = opener


def get_summaries_stream_opener() -> BatchStreamOpenerFn | None:
    """読み込み済みの ColumnExtractor.OpenSummariesBatchStream 関数（未読み込み時は None）。"""
    return _summaries_stream_opener


def set_summaries_stream_opener(opener: BatchStreamOpenerFn | None) -> None:
    """Summaries の CSR バッチリーダー生成関数を差し替える（主にテスト・初期化解除用）。"""
    global _summaries_stream_opener
    _summaries_stream_opener = opener


def get_summary_stream_opener() -> BatchStreamOpenerFn | None:
    """読み込み済みの ColumnExtractor.OpenSummaryBatchStream 関数（未読み込み時は None）。"""
    return _summary_stream_opener


def set_summary_stream_opener(opener: BatchStreamOpenerFn | None) -> None:
    """Summary の CSR バッチリーダー生成関数を差し替える（主にテスト・初期化解除用）。"""
    global _summary_stream_opener
    _summary_stream_opener = opener


def get_parallel_fetcher() -> ParallelFetcherProtocol | None:
    """読み込み済みの ParallelBatchFetcher クラス／オブジェクト（未読み込み時は None）。"""
    return _parallel_fetcher


def set_parallel_fetcher(fetcher: ParallelFetcherProtocol | None) -> None:
    """並列フェッチャーを差し替える（主にテスト・初期化解除用）。"""
    global _parallel_fetcher
    _parallel_fetcher = fetcher


def reset_bridge() -> None:
    """ブリッジの全フックを未読み込み状態へ戻す（主にテスト用）。"""
    global _extractor, _batch_stream_opener, _parallel_fetcher
    global _summaries_stream_opener, _summary_stream_opener
    _extractor = None
    _batch_stream_opener = None
    _summaries_stream_opener = None
    _summary_stream_opener = None
    _parallel_fetcher = None


def _materialize_buffer(raw: Buffer | Iterable[int]) -> Buffer:
    """Buffer Protocol 非対応の Iterable[int] のみを bytes へ変換する（フォールバック用）。

    C レベルの Buffer Protocol（PyObject_GetBuffer）に対応するオブジェクトは
    コピーせずにそのまま返す。int 等の非反復オブジェクトを bytes(n) で誤変換しないよう
    Iterable でない場合は TypeError をそのまま送出する。
    """
    try:
        with memoryview(cast(Buffer, raw)):
            return cast(Buffer, raw)
    except TypeError:
        if not isinstance(raw, Iterable):
            raise
        return bytes(raw)


def _copy_single_via_copy_to(
    point_name: str,
    packed: ColumnPackResultProtocol,
    copy_to: Callable[[int, int, int, int], object],
) -> PointColumns:
    """ColumnPackResult.CopyTo（Marshal.Copy）で 4 本の bytearray へ一括転送して構築する。"""
    count = packed.Count
    if count == 0:
        return point_columns_from_buffers(point_name, b"", b"", b"", b"")
    ts_buf = bytearray(count * 8)
    val_buf = bytearray(count * 8)
    q_buf = bytearray(count)
    f_buf = bytearray(count)
    c_ts = (ctypes.c_char * len(ts_buf)).from_buffer(ts_buf)
    c_val = (ctypes.c_char * len(val_buf)).from_buffer(val_buf)
    c_q = (ctypes.c_char * len(q_buf)).from_buffer(q_buf)
    c_f = (ctypes.c_char * len(f_buf)).from_buffer(f_buf)
    try:
        copy_to(
            ctypes.addressof(c_ts),
            ctypes.addressof(c_val),
            ctypes.addressof(c_q),
            ctypes.addressof(c_f),
        )
    finally:
        del c_ts, c_val, c_q, c_f
    return point_columns_from_buffers(point_name, ts_buf, val_buf, q_buf, f_buf)


BatchBuffers = tuple[Buffer, Buffer, Buffer, Buffer, Buffer]
"""CSR バッチの 5 本のバッファ（offsets・timestamps_us・values・qualities・flags）。"""


def _batch_buffers(batch: BatchColumnPackResultProtocol) -> BatchBuffers:
    return (
        cast(Buffer, batch.OffsetsBytes),
        cast(Buffer, batch.TimestampsUsBytes),
        cast(Buffer, batch.ValuesBytes),
        cast(Buffer, batch.QualitiesBytes),
        cast(Buffer, batch.FlagsBytes),
    )


def _decode_batch_buffers[T](
    batch: BatchColumnPackResultProtocol,
    point_count: int,
    decode: Callable[[BatchBuffers], T],
) -> T:
    """CSR バッチのバッファを 3 段の経路（Buffer Protocol → CopyTo → bytes()）で decode に渡す。"""
    try:
        return decode(_batch_buffers(batch))
    except TypeError:
        copy_to = getattr(batch, "CopyTo", None)
        if callable(copy_to):
            return decode(
                _copy_batch_buffers(
                    point_count, batch, cast(Callable[[int, int, int, int, int], object], copy_to)
                )
            )
        offsets, ts, values, qualities, flags = (
            batch.OffsetsBytes,
            batch.TimestampsUsBytes,
            batch.ValuesBytes,
            batch.QualitiesBytes,
            batch.FlagsBytes,
        )
        return decode(
            (
                _materialize_buffer(offsets),
                _materialize_buffer(ts),
                _materialize_buffer(values),
                _materialize_buffer(qualities),
                _materialize_buffer(flags),
            )
        )


def _copy_batch_buffers(
    point_count: int,
    batch: BatchColumnPackResultProtocol,
    copy_to: Callable[[int, int, int, int, int], object],
) -> BatchBuffers:
    """BatchColumnPackResult.CopyTo（Marshal.Copy）で 5 本の bytearray へ一括転送する。"""
    total_events = batch.TotalEventCount
    offsets_buf = bytearray((point_count + 1) * 8)
    c_offsets = (ctypes.c_char * len(offsets_buf)).from_buffer(offsets_buf)
    if total_events == 0:
        try:
            copy_to(ctypes.addressof(c_offsets), 0, 0, 0, 0)
        finally:
            del c_offsets
        return offsets_buf, b"", b"", b"", b""

    ts_buf = bytearray(total_events * 8)
    val_buf = bytearray(total_events * 8)
    q_buf = bytearray(total_events)
    f_buf = bytearray(total_events)
    c_ts = (ctypes.c_char * len(ts_buf)).from_buffer(ts_buf)
    c_val = (ctypes.c_char * len(val_buf)).from_buffer(val_buf)
    c_q = (ctypes.c_char * len(q_buf)).from_buffer(q_buf)
    c_f = (ctypes.c_char * len(f_buf)).from_buffer(f_buf)
    try:
        copy_to(
            ctypes.addressof(c_offsets),
            ctypes.addressof(c_ts),
            ctypes.addressof(c_val),
            ctypes.addressof(c_q),
            ctypes.addressof(c_f),
        )
    finally:
        del c_offsets, c_ts, c_val, c_q, c_f
    return offsets_buf, ts_buf, val_buf, q_buf, f_buf


def _has_parallel_methods(obj: object) -> bool:
    return (
        callable(getattr(obj, "OpenRecordedParallel", None))
        and callable(getattr(obj, "OpenInterpolatedParallel", None))
        and callable(getattr(obj, "OpenPlotParallel", None))
    )


def load_bridge(dll_path: Path | str | None = None) -> bool:
    """オプションの C# ブリッジ DLL を pythonnet 経由で読み込む。

    読み込みに成功したら True を返す。パス未指定・ファイル不在・pythonnet 未導入・
    アセンブリ読み込み失敗時は既存状態を壊さず False を返し、Python ループへフォールバックする。
    """
    global _extractor, _batch_stream_opener, _parallel_fetcher
    global _summaries_stream_opener, _summary_stream_opener
    raw_path = str(dll_path) if dll_path is not None else os.environ.get(BRIDGE_DLL_ENV, "")
    if not raw_path:
        return False

    path = Path(raw_path)
    if not path.is_file():
        return False

    try:
        clr = importlib.import_module("clr")
        file_not_found = importlib.import_module("System.IO").FileNotFoundException
        net_exception = importlib.import_module("System").Exception
    except (ImportError, AttributeError):
        return False

    parent = str(path.resolve().parent)
    if parent not in sys.path:
        sys.path.append(parent)

    try:
        clr.AddReference(path.stem)
    except (file_not_found, net_exception, OSError, RuntimeError):
        return False

    try:
        bridge_module = importlib.import_module(_BRIDGE_MODULE)
        extractor_cls = bridge_module.ColumnExtractor
        extract_fn: ColumnExtractorFn = extractor_cls.ExtractColumns
    except (ImportError, AttributeError):
        return False

    if not callable(extract_fn):
        return False

    raw_batch_opener = getattr(extractor_cls, "OpenBatchStream", None)
    batch_opener: BatchStreamOpenerFn | None = (
        cast(BatchStreamOpenerFn, raw_batch_opener) if callable(raw_batch_opener) else None
    )
    raw_parallel = getattr(bridge_module, "ParallelBatchFetcher", None)
    parallel_fetcher: ParallelFetcherProtocol | None = (
        cast(ParallelFetcherProtocol, raw_parallel) if _has_parallel_methods(raw_parallel) else None
    )

    _extractor = extract_fn
    _batch_stream_opener = batch_opener
    _summaries_stream_opener = _optional_opener(extractor_cls, "OpenSummariesBatchStream")
    _summary_stream_opener = _optional_opener(extractor_cls, "OpenSummaryBatchStream")
    _parallel_fetcher = parallel_fetcher
    return True


def _optional_opener(extractor_cls: object, name: str) -> BatchStreamOpenerFn | None:
    """旧版の DLL にないメソッドは None にする（その取得だけ直列の経路を使う）。"""
    raw = getattr(extractor_cls, name, None)
    return cast(BatchStreamOpenerFn, raw) if callable(raw) else None


def extract_point_columns(point_name: str, values: object) -> PointColumns | None:
    """ブリッジが有効なら 1 回の呼び出しで列抽出し PointColumns を返す。未有効なら None。

    1. 4 本の配列を直接 point_columns_from_buffers（PyObject_GetBuffer / PyBUF_SIMPLE）へ渡す
    2. TypeError 時、CopyTo（Marshal.Copy）があれば Python bytearray へネイティブ一括転送する
    3. CopyTo がない Iterable[int] のみ bytes へ変換して再試行する
    """
    extractor = _extractor
    if extractor is None:
        return None
    packed = extractor(values)
    ts_raw = packed.TimestampsUsBytes
    val_raw = packed.ValuesBytes
    q_raw = packed.QualitiesBytes
    flag_raw = packed.FlagsBytes
    try:
        return point_columns_from_buffers(
            point_name,
            cast(Buffer, ts_raw),
            cast(Buffer, val_raw),
            cast(Buffer, q_raw),
            cast(Buffer, flag_raw),
        )
    except TypeError:
        copy_to = getattr(packed, "CopyTo", None)
        if callable(copy_to):
            return _copy_single_via_copy_to(
                point_name, packed, cast(Callable[[int, int, int, int], object], copy_to)
            )
        return point_columns_from_buffers(
            point_name,
            _materialize_buffer(ts_raw),
            _materialize_buffer(val_raw),
            _materialize_buffer(q_raw),
            _materialize_buffer(flag_raw),
        )


def decode_batch_pack(
    batch: BatchColumnPackResultProtocol,
) -> tuple[tuple[PointColumns, ...], tuple[PointError, ...]]:
    """BatchColumnPackResult を Rust CSR デコーダーで PointColumns と PointError の組へ変換する。"""
    point_names = list(batch.PointNames)
    columns = _decode_batch_buffers(
        batch,
        len(point_names),
        lambda buffers: point_columns_batch_from_buffers(point_names, *buffers),
    )
    return columns, _batch_errors(batch)


def decode_summary_batch_pack(
    batch: BatchColumnPackResultProtocol,
) -> tuple[tuple[PointSummaryColumns, ...], tuple[PointError, ...]]:
    """サマリーの BatchColumnPackResult を PointSummaryColumns と PointError にする。

    エントリーごとのサマリー種別は EntryKeys から読む（旧版の DLL にはないため TypeError）。
    """
    point_names = list(batch.PointNames)
    raw_keys = getattr(batch, "EntryKeys", None)
    if raw_keys is None:
        raise TypeError("summary batch has no EntryKeys (outdated bridge DLL)")
    keys = [int(key) for key in cast(Iterable[int], raw_keys)]
    summaries = _decode_batch_buffers(
        batch,
        len(point_names),
        lambda buffers: point_summary_columns_batch_from_buffers(point_names, keys, *buffers),
    )
    return summaries, _batch_errors(batch)


def _batch_errors(batch: BatchColumnPackResultProtocol) -> tuple[PointError, ...]:
    return tuple(
        PointError(name, PointErrorKind.DATA_ERROR, message)
        for name, message in zip(batch.ErrorPointNames, batch.ErrorMessages, strict=True)
    )


def _drain_batch_reader(
    open_reader: Callable[[], BatchReaderProtocol],
) -> Generator[tuple[int, ColumnsResult], None, None]:
    """BatchReaderProtocol を最初の next() で開き、終了・中断時に必ず Dispose() を呼ぶ。"""
    reader = open_reader()
    try:
        while True:
            batch = reader.ReadNextBatch()
            if batch is None:
                return
            window_index = batch.WindowIndex
            columns, errors = decode_batch_pack(batch)
            for col in columns:
                yield window_index, col
            for err in errors:
                yield window_index, err
    finally:
        reader.Dispose()


def _drain_summary_batch_reader(
    open_reader: Callable[[], BatchReaderProtocol],
) -> Generator[tuple[int, SummaryColumnsResult], None, None]:
    """サマリーの BatchReaderProtocol を最初の next() で開き、必ず Dispose() を呼ぶ。"""
    reader = open_reader()
    try:
        while True:
            batch = reader.ReadNextBatch()
            if batch is None:
                return
            window_index = batch.WindowIndex
            summaries, errors = decode_summary_batch_pack(batch)
            for item in summaries:
                yield window_index, item
            for err in errors:
                yield window_index, err
    finally:
        reader.Dispose()


def _iter_batch_reader_items(
    open_reader: Callable[[], BatchReaderProtocol],
) -> Generator[ColumnsResult, None, None]:
    """単一時間窓の BatchReaderProtocol を最初の next() で開き、必ず Dispose() を呼ぶ。"""
    reader = open_reader()
    try:
        while True:
            batch = reader.ReadNextBatch()
            if batch is None:
                return
            columns, errors = decode_batch_pack(batch)
            yield from columns
            yield from errors
    finally:
        reader.Dispose()


def _iter_summary_batch_reader_items(
    open_reader: Callable[[], BatchReaderProtocol],
) -> Generator[SummaryColumnsResult, None, None]:
    """単一時間窓のサマリー BatchReaderProtocol を最初の next() で開き、必ず Dispose() を呼ぶ。"""
    reader = open_reader()
    try:
        while True:
            batch = reader.ReadNextBatch()
            if batch is None:
                return
            summaries, errors = decode_summary_batch_pack(batch)
            yield from summaries
            yield from errors
    finally:
        reader.Dispose()


def iter_batch_stream_results(
    stream: object,
    *,
    max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[ColumnsResult, None, None] | None:
    """OpenBatchStream が有効なら CSR 一括パック経由の遅延イテレータを返す。未有効なら None。"""
    opener = _batch_stream_opener
    if opener is None:
        return None
    return _iter_batch_reader_items(lambda: opener(stream, max_tags, max_events))


def iter_summaries_batch_stream_results(
    stream: object,
    *,
    max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[SummaryColumnsResult, None, None] | None:
    """OpenSummariesBatchStream が有効なら PIPointList.Summaries の結果の遅延イテレータを返す。"""
    opener = _summaries_stream_opener
    if opener is None:
        return None
    return _iter_summary_batch_reader_items(lambda: opener(stream, max_tags, max_events))


def iter_summary_batch_stream_results(
    stream: object,
    *,
    max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[SummaryColumnsResult, None, None] | None:
    """OpenSummaryBatchStream が有効なら PIPointList.Summary の結果の遅延イテレータを返す。"""
    opener = _summary_stream_opener
    if opener is None:
        return None
    return _iter_summary_batch_reader_items(lambda: opener(stream, max_tags, max_events))


class _ParallelOpenMethod(Protocol):
    def __call__(self, *args: object) -> BatchReaderProtocol: ...


def _resolve_parallel_method(method_name: str) -> _ParallelOpenMethod | None:
    """ParallelBatchFetcher の指定したメソッドを返す。未有効またはメソッド不在なら None。"""
    fetcher = _parallel_fetcher
    if fetcher is None:
        return None
    method = getattr(fetcher, method_name, None)
    if not callable(method):
        return None
    return cast(_ParallelOpenMethod, method)


def _parallel_tail(
    max_concurrency: int,
    queue_capacity: int | None,
    batch_max_tags: int,
    batch_max_events: int,
) -> tuple[int, int, int, int]:
    q_cap = max_concurrency * 2 if queue_capacity is None else queue_capacity
    return max_concurrency, q_cap, batch_max_tags, batch_max_events


def _iter_parallel_columns(
    method_name: str, *args: object
) -> Generator[tuple[int, ColumnsResult], None, None] | None:
    method = _resolve_parallel_method(method_name)
    if method is None:
        return None
    return _drain_batch_reader(lambda: method(*args))


def _iter_parallel_summaries_stream(
    method_name: str, *args: object
) -> Generator[tuple[int, SummaryColumnsResult], None, None] | None:
    method = _resolve_parallel_method(method_name)
    if method is None:
        return None
    return _drain_summary_batch_reader(lambda: method(*args))


def iter_parallel_summaries(
    point_list: object,
    time_ranges: object,
    summary_duration: object,
    summary_types: object,
    calculation_basis: object,
    time_type: object,
    page_type: object,
    page_size: int,
    operation_timeout_seconds: float,
    max_concurrency: int,
    *,
    queue_capacity: int | None = None,
    batch_max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    batch_max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[tuple[int, SummaryColumnsResult], None, None] | None:
    """OpenSummariesParallel が有効なら (window_index, SummaryColumnsResult) 列を返す。"""
    return _iter_parallel_summaries_stream(
        PARALLEL_SUMMARIES,
        point_list,
        time_ranges,
        summary_duration,
        summary_types,
        calculation_basis,
        time_type,
        page_type,
        page_size,
        operation_timeout_seconds,
        *_parallel_tail(max_concurrency, queue_capacity, batch_max_tags, batch_max_events),
    )


def iter_parallel_summary(
    point_list: object,
    time_range: object,
    summary_types: object,
    calculation_basis: object,
    time_type: object,
    page_type: object,
    page_size: int,
    operation_timeout_seconds: float,
    max_concurrency: int,
    *,
    queue_capacity: int | None = None,
    batch_max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    batch_max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[tuple[int, SummaryColumnsResult], None, None] | None:
    """OpenSummaryParallel が有効なら (0, SummaryColumnsResult) 列を返す。"""
    return _iter_parallel_summaries_stream(
        PARALLEL_SUMMARY,
        point_list,
        time_range,
        summary_types,
        calculation_basis,
        time_type,
        page_type,
        page_size,
        operation_timeout_seconds,
        *_parallel_tail(max_concurrency, queue_capacity, batch_max_tags, batch_max_events),
    )


def iter_parallel_recorded_by_count(
    point_list: object,
    start_time: object,
    count: int,
    forward: bool,
    boundary_type: object,
    filter_expression: str | None,
    include_filtered_values: bool,
    page_type: object,
    page_size: int,
    operation_timeout_seconds: float,
    max_concurrency: int,
    *,
    queue_capacity: int | None = None,
    batch_max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    batch_max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[tuple[int, ColumnsResult], None, None] | None:
    """OpenRecordedByCountParallel が有効なら (0, ColumnsResult) 列を返す。"""
    return _iter_parallel_columns(
        PARALLEL_RECORDED_BY_COUNT,
        point_list,
        start_time,
        count,
        forward,
        boundary_type,
        filter_expression,
        include_filtered_values,
        page_type,
        page_size,
        operation_timeout_seconds,
        *_parallel_tail(max_concurrency, queue_capacity, batch_max_tags, batch_max_events),
    )


def iter_parallel_interpolated_by_count(
    point_list: object,
    time_range: object,
    number_of_values: int,
    filter_expression: str | None,
    include_filtered_values: bool,
    page_type: object,
    page_size: int,
    operation_timeout_seconds: float,
    max_concurrency: int,
    *,
    queue_capacity: int | None = None,
    batch_max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    batch_max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[tuple[int, ColumnsResult], None, None] | None:
    """OpenInterpolatedByCountParallel が有効なら (0, ColumnsResult) 列を返す。"""
    return _iter_parallel_columns(
        PARALLEL_INTERPOLATED_BY_COUNT,
        point_list,
        time_range,
        number_of_values,
        filter_expression,
        include_filtered_values,
        page_type,
        page_size,
        operation_timeout_seconds,
        *_parallel_tail(max_concurrency, queue_capacity, batch_max_tags, batch_max_events),
    )


def iter_parallel_interpolated_at_times(
    point_list: object,
    times: object,
    times_per_chunk: int,
    filter_expression: str | None,
    include_filtered_values: bool,
    page_type: object,
    page_size: int,
    operation_timeout_seconds: float,
    max_concurrency: int,
    *,
    queue_capacity: int | None = None,
    batch_max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    batch_max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[tuple[int, ColumnsResult], None, None] | None:
    """OpenInterpolatedAtTimesParallel が有効なら (chunk_index, ColumnsResult) 列を返す。"""
    return _iter_parallel_columns(
        PARALLEL_INTERPOLATED_AT_TIMES,
        point_list,
        times,
        times_per_chunk,
        filter_expression,
        include_filtered_values,
        page_type,
        page_size,
        operation_timeout_seconds,
        *_parallel_tail(max_concurrency, queue_capacity, batch_max_tags, batch_max_events),
    )


def iter_parallel_recorded(
    point_list: object,
    time_ranges: object,
    boundary_type: object,
    filter_expression: str | None,
    include_filtered_values: bool,
    max_count: int,
    page_type: object,
    page_size: int,
    operation_timeout_seconds: float,
    max_concurrency: int,
    *,
    queue_capacity: int | None = None,
    batch_max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    batch_max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[tuple[int, ColumnsResult], None, None] | None:
    """OpenRecordedParallel が有効なら (window_index, ColumnsResult) 列を返す。"""
    return _iter_parallel_columns(
        PARALLEL_RECORDED,
        point_list,
        time_ranges,
        boundary_type,
        filter_expression,
        include_filtered_values,
        max_count,
        page_type,
        page_size,
        operation_timeout_seconds,
        *_parallel_tail(max_concurrency, queue_capacity, batch_max_tags, batch_max_events),
    )


def iter_parallel_interpolated(
    point_list: object,
    time_ranges: object,
    interval: object,
    filter_expression: str | None,
    include_filtered_values: bool,
    page_type: object,
    page_size: int,
    operation_timeout_seconds: float,
    max_concurrency: int,
    *,
    queue_capacity: int | None = None,
    batch_max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    batch_max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[tuple[int, ColumnsResult], None, None] | None:
    """OpenInterpolatedParallel が有効なら (window_index, ColumnsResult) 列を返す。"""
    return _iter_parallel_columns(
        PARALLEL_INTERPOLATED,
        point_list,
        time_ranges,
        interval,
        filter_expression,
        include_filtered_values,
        page_type,
        page_size,
        operation_timeout_seconds,
        *_parallel_tail(max_concurrency, queue_capacity, batch_max_tags, batch_max_events),
    )


def iter_parallel_plot(
    point_list: object,
    time_ranges: object,
    intervals: int,
    page_type: object,
    page_size: int,
    operation_timeout_seconds: float,
    max_concurrency: int,
    *,
    queue_capacity: int | None = None,
    batch_max_tags: int = DEFAULT_BATCH_MAX_TAGS,
    batch_max_events: int = DEFAULT_BATCH_MAX_EVENTS,
) -> Generator[tuple[int, ColumnsResult], None, None] | None:
    """ParallelBatchFetcher.OpenPlotParallel が有効なら (window_index, ColumnsResult) 列を返す。"""
    return _iter_parallel_columns(
        PARALLEL_PLOT,
        point_list,
        time_ranges,
        intervals,
        page_type,
        page_size,
        operation_timeout_seconds,
        *_parallel_tail(max_concurrency, queue_capacity, batch_max_tags, batch_max_events),
    )
