"""オプションの C# ブリッジ DLL（AfsdkWrapper.Bridge.dll）の読み込みと O(1) 列抽出。

本物の AF SDK 環境で環境変数 AFSDK_BRIDGE_DLL（または明示パス）が指定されている場合に
読み込みを試み、未導入・読み込み失敗時はエラーにせず既存の Python ループへフォールバックする。
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Buffer, Callable, Iterable
from pathlib import Path
from typing import Protocol, cast

from afsdk_wrapper.core import PointColumns, point_columns_from_buffers

BRIDGE_DLL_ENV = "AFSDK_BRIDGE_DLL"
"""オプションの C# ブリッジ DLL（AfsdkWrapper.Bridge.dll）のパスを指定する環境変数。"""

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


ColumnExtractorFn = Callable[[object], ColumnPackResultProtocol]
"""AFValues を受け取り 4 本の連続バイト列パックを返す C# 静的メソッドの型。"""

_extractor: ColumnExtractorFn | None = None


def is_bridge_loaded() -> bool:
    """オプションの C# ブリッジ DLL が現在有効かどうかを返す。"""
    return _extractor is not None


def get_column_extractor() -> ColumnExtractorFn | None:
    """読み込み済みの ColumnExtractor.ExtractColumns 関数（未読み込み時は None）。"""
    return _extractor


def set_column_extractor(extractor: ColumnExtractorFn | None) -> None:
    """抽出関数を差し替える（主にテスト・初期化解除用）。"""
    global _extractor
    _extractor = extractor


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


def load_bridge(dll_path: Path | str | None = None) -> bool:
    """オプションの C# ブリッジ DLL を pythonnet 経由で読み込む。

    読み込みに成功したら True を返す。パス未指定・ファイル不在・pythonnet 未導入・
    アセンブリ読み込み失敗時は既存状態を壊さず False を返し、Python ループへフォールバックする。
    """
    global _extractor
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

    _extractor = extract_fn
    return True


def extract_point_columns(point_name: str, values: object) -> PointColumns | None:
    """ブリッジが有効なら 1 回の呼び出しで列抽出し PointColumns を返す。未有効なら None。

    まず 4 本の配列を直接 point_columns_from_buffers（PyObject_GetBuffer / PyBUF_SIMPLE）へ渡し、
    isinstance(..., Buffer) に依存せず pythonnet の .NET 配列等をゼロコピー借用する。
    Buffer Protocol 非対応の Iterable[int] で TypeError が起きた場合のみ
    bytes へ変換して再試行する。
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
        return point_columns_from_buffers(
            point_name,
            _materialize_buffer(ts_raw),
            _materialize_buffer(val_raw),
            _materialize_buffer(q_raw),
            _materialize_buffer(flag_raw),
        )
