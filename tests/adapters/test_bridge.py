"""オプション C# ブリッジ DLL（adapters/bridge.py）の読み込み・フォールバック・列抽出テスト。"""

from __future__ import annotations

import ctypes
import math
import struct
import sys
from collections.abc import Buffer, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFValues, AFValueStatus
from OSIsoft.AF.PI import (
    PIException,
    PIPageType,
    PIPagingConfiguration,
    PIPointList,
    PIPointType,
)
from OSIsoft.AF.Time import AFTimeRange
from System import (
    AggregateException,
    ArgumentException,
    ArgumentOutOfRangeException,
    Convert,
    FormatException,
    OperationCanceledException,
)
from System import Exception as NetException
from System.Collections.Generic import List

from afsdk_wrapper.adapters import (
    PointDataError,
    convert,
    is_bridge_loaded,
    load_afsdk,
    load_bridge,
)
from afsdk_wrapper.adapters.bridge import (
    BRIDGE_DLL_ENV,
    MAX_CONCURRENCY,
    BatchColumnPackResultProtocol,
    BatchReaderProtocol,
    decode_batch_pack,
    get_batch_stream_opener,
    get_column_extractor,
    get_parallel_fetcher,
    is_batch_bridge_loaded,
    is_parallel_bridge_loaded,
    reset_bridge,
    set_batch_stream_opener,
    set_column_extractor,
    set_parallel_fetcher,
)
from afsdk_wrapper.adapters.client import PIClient
from afsdk_wrapper.adapters.loader import ASSEMBLY_DIR_ENV
from afsdk_wrapper.core import (
    COLUMN_FLAG_ANNOTATED,
    COLUMN_FLAG_NUMERIC,
    COLUMN_FLAG_SUBSTITUTED,
    COLUMN_QUALITY_BAD,
    COLUMN_QUALITY_GOOD,
    COLUMN_QUALITY_QUESTIONABLE,
    InvalidArgumentError,
    PageType,
    PointColumns,
    PointError,
    PointErrorKind,
)


class _FileNotFoundException(Exception):
    pass


class _Clr(ModuleType):
    def __init__(self, fail_on: dict[str, Exception] | None = None) -> None:
        super().__init__("clr")
        self.references: list[str] = []
        self._fail_on = fail_on or {}

    def AddReference(self, name: str) -> None:
        if name in self._fail_on:
            raise self._fail_on[name]
        self.references.append(name)


class _SystemIO(ModuleType):
    FileNotFoundException = _FileNotFoundException

    def __init__(self) -> None:
        super().__init__("System.IO")


@dataclass(frozen=True)
class _FakePackResult:
    Count: int
    TimestampsUsBytes: Buffer | Iterable[int]
    ValuesBytes: Buffer | Iterable[int]
    QualitiesBytes: Buffer | Iterable[int]
    FlagsBytes: Buffer | Iterable[int]


def _pack_af_values(values: object, *, as_list: bool = False) -> _FakePackResult:
    """C# の ColumnExtractor.ExtractColumns と同じバイナリレイアウトを生成するテスト用実装。"""
    assert isinstance(values, AFValues)
    ts_chunks: list[bytes] = []
    val_chunks: list[bytes] = []
    qualities = bytearray()
    flags = bytearray()
    for item in values:
        ts = item.Timestamp
        assert ts is not None
        micros = round(ts.UtcSeconds * 1_000_000.0)
        ts_chunks.append(struct.pack("<q", micros))

        status = Convert.ToInt32(item.Status)
        q_bits = status & 192
        if q_bits == 0:
            qualities.append(COLUMN_QUALITY_BAD)
        elif q_bits == 64:
            qualities.append(COLUMN_QUALITY_QUESTIONABLE)
        else:
            qualities.append(COLUMN_QUALITY_GOOD)

        flag = 0
        if (status & 60) != 0:
            flag |= COLUMN_FLAG_SUBSTITUTED
        if (status & 32768) != 0:
            flag |= COLUMN_FLAG_ANNOTATED

        raw = item.Value
        if isinstance(raw, bool):
            val_chunks.append(struct.pack("<d", 1.0 if raw else 0.0))
            flag |= COLUMN_FLAG_NUMERIC
        elif isinstance(raw, int | float):
            val_chunks.append(struct.pack("<d", float(raw)))
            flag |= COLUMN_FLAG_NUMERIC
        else:
            val_chunks.append(struct.pack("<d", math.nan))
        flags.append(flag)

    ts_bytes = b"".join(ts_chunks)
    val_bytes = b"".join(val_chunks)
    q_bytes = bytes(qualities)
    f_bytes = bytes(flags)
    if as_list:
        return _FakePackResult(
            Count=values.Count,
            TimestampsUsBytes=list(ts_bytes),
            ValuesBytes=list(val_bytes),
            QualitiesBytes=list(q_bytes),
            FlagsBytes=list(f_bytes),
        )
    return _FakePackResult(
        Count=values.Count,
        TimestampsUsBytes=ts_bytes,
        ValuesBytes=val_bytes,
        QualitiesBytes=q_bytes,
        FlagsBytes=f_bytes,
    )


def _install_fake_bridge_module(monkeypatch: pytest.MonkeyPatch, extractor: object) -> ModuleType:
    class _ColumnExtractor:
        ExtractColumns = staticmethod(extractor) if callable(extractor) else extractor

    bridge_mod = ModuleType("AfsdkWrapper.Bridge")
    bridge_mod.ColumnExtractor = _ColumnExtractor  # type: ignore[attr-defined]
    parent_mod = ModuleType("AfsdkWrapper")
    parent_mod.Bridge = bridge_mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "AfsdkWrapper", parent_mod)
    monkeypatch.setitem(sys.modules, "AfsdkWrapper.Bridge", bridge_mod)
    return bridge_mod


def test_load_bridge_returns_false_when_unconfigured_or_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(BRIDGE_DLL_ENV, raising=False)
    assert load_bridge() is False
    assert is_bridge_loaded() is False

    assert load_bridge(tmp_path / "AfsdkWrapper.Bridge.dll") is False
    assert load_bridge(tmp_path) is False
    assert is_bridge_loaded() is False


def test_load_bridge_returns_false_when_pythonnet_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dll = tmp_path / "AfsdkWrapper.Bridge.dll"
    dll.write_bytes(b"")
    monkeypatch.setitem(sys.modules, "clr", None)
    assert load_bridge(dll) is False
    assert is_bridge_loaded() is False


@pytest.mark.parametrize(
    "error",
    [
        _FileNotFoundException("missing"),
        NetException("bad image format"),
        OSError("cannot load"),
    ],
)
def test_load_bridge_returns_false_on_add_reference_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: Exception
) -> None:
    dll = tmp_path / "AfsdkWrapper.Bridge.dll"
    dll.write_bytes(b"")
    monkeypatch.setitem(sys.modules, "clr", _Clr(fail_on={"AfsdkWrapper.Bridge": error}))
    monkeypatch.setitem(sys.modules, "System.IO", _SystemIO())
    monkeypatch.setattr(sys, "path", list(sys.path))

    assert load_bridge(dll) is False
    assert is_bridge_loaded() is False


def test_load_bridge_preserves_existing_state_when_module_or_symbol_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dll = tmp_path / "AfsdkWrapper.Bridge.dll"
    dll.write_bytes(b"")
    monkeypatch.setitem(sys.modules, "clr", _Clr())
    monkeypatch.setitem(sys.modules, "System.IO", _SystemIO())
    monkeypatch.setattr(sys, "path", list(sys.path))

    set_column_extractor(_pack_af_values)
    # モジュール不在
    monkeypatch.setitem(sys.modules, "AfsdkWrapper.Bridge", None)
    assert load_bridge(dll) is False
    assert get_column_extractor() is _pack_af_values

    # ExtractColumns が呼び出し可能でない場合も既存状態を壊さない
    _install_fake_bridge_module(monkeypatch, extractor="not-callable")
    assert load_bridge(dll) is False
    assert get_column_extractor() is _pack_af_values


def test_load_bridge_explicit_and_via_load_afsdk(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dll = tmp_path / "AfsdkWrapper.Bridge.dll"
    dll.write_bytes(b"")
    clr = _Clr()
    monkeypatch.setitem(sys.modules, "clr", clr)
    monkeypatch.setitem(sys.modules, "System.IO", _SystemIO())
    monkeypatch.delenv(ASSEMBLY_DIR_ENV, raising=False)
    monkeypatch.delenv(BRIDGE_DLL_ENV, raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    _install_fake_bridge_module(monkeypatch, _pack_af_values)

    assert load_bridge(dll) is True
    assert is_bridge_loaded() is True
    assert get_column_extractor() is _pack_af_values
    assert str(tmp_path.resolve()) in sys.path
    assert clr.references == ["AfsdkWrapper.Bridge"]

    # load_afsdk() は AFSDK_BRIDGE_DLL が設定されていれば自動でブリッジを読み込む
    set_column_extractor(None)
    clr.references.clear()
    monkeypatch.setenv(BRIDGE_DLL_ENV, str(dll))
    load_afsdk()
    assert clr.references == ["OSIsoft.AFSDK", "AfsdkWrapper.Bridge"]
    assert is_bridge_loaded() is True


def test_load_afsdk_ignores_unavailable_bridge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clr = _Clr()
    monkeypatch.setitem(sys.modules, "clr", clr)
    monkeypatch.setitem(sys.modules, "System.IO", _SystemIO())
    monkeypatch.delenv(ASSEMBLY_DIR_ENV, raising=False)
    monkeypatch.setenv(BRIDGE_DLL_ENV, str(tmp_path / "missing.dll"))

    load_afsdk()
    assert clr.references == ["OSIsoft.AFSDK"]
    assert is_bridge_loaded() is False


@pytest.mark.parametrize("as_list", [False, True])
def test_to_point_columns_and_client_use_bridge_and_match_python_fallback(
    as_list: bool,
) -> None:
    day = datetime(2025, 12, 31, tzinfo=UTC)
    end = day + timedelta(days=1)
    flow = FakePoint(
        "Plant.Flow",
        PIPointType.Float64,
        events=(
            FakeEvent(day, 10.5),
            FakeEvent(
                day + timedelta(hours=3),
                20,
                status=AFValueStatus.Good | AFValueStatus.Substituted,
            ),
            FakeEvent(
                day + timedelta(hours=6),
                True,
                status=AFValueStatus.Questionable | AFValueStatus.Annotated,
            ),
            FakeEvent.system_state(day + timedelta(hours=12), "I/O Timeout"),
        ),
    )
    empty = FakePoint("Plant.Empty", PIPointType.Float64, events=())
    register_server("PIDA01", (flow, empty), default=True)
    client = PIClient.connect("PIDA01")

    expected_flow = client.recorded_values_columns("Plant.Flow", day, end)
    expected_empty = client.recorded_values_columns("Plant.Empty", day, end)
    expected_interp = client.interpolated_values_columns("Plant.Flow", day, end, "6h")

    calls: list[int] = []

    def counting_extractor(values: object) -> _FakePackResult:
        assert isinstance(values, AFValues)
        calls.append(values.Count)
        return _pack_af_values(values, as_list=as_list)

    set_column_extractor(counting_extractor)
    assert is_bridge_loaded() is True

    bridged_flow = client.recorded_values_columns("Plant.Flow", day, end)
    bridged_empty = client.recorded_values_columns("Plant.Empty", day, end)
    bridged_interp = client.interpolated_values_columns("Plant.Flow", day, end, "6h")
    bulk = client.recorded_values_columns(["Plant.Flow", "Plant.Missing", "Plant.Empty"], day, end)

    assert calls == [4, 0, 5, 4, 0]
    assert bridged_flow == expected_flow
    assert math.isnan(bridged_flow.values[3])
    assert bridged_flow.flags[1] == (COLUMN_FLAG_SUBSTITUTED | COLUMN_FLAG_NUMERIC)
    assert bridged_flow.flags[2] == (COLUMN_FLAG_ANNOTATED | COLUMN_FLAG_NUMERIC)
    assert bridged_empty == expected_empty
    assert len(bridged_empty) == 0
    assert bridged_interp == expected_interp
    assert isinstance(bulk[0], PointColumns)
    assert bulk[0] == expected_flow
    assert bulk[1] == PointError(
        "Plant.Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Plant.Missing"
    )
    assert isinstance(bulk[2], PointColumns)
    assert bulk[2] == expected_empty

    # 解除後は Python フォールバックへ戻る
    set_column_extractor(None)
    assert is_bridge_loaded() is False
    fallback = client.recorded_values_columns("Plant.Flow", day, end)
    assert fallback == expected_flow
    assert calls == [4, 0, 5, 4, 0]


def test_bridge_net_exception_is_translated_to_invalid_argument() -> None:
    day = datetime(2025, 12, 31, tzinfo=UTC)
    flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(day, 1.0),))
    register_server("PIDA01", (flow,), default=True)
    client = PIClient.connect("PIDA01")

    def failing_extractor(values: object) -> _FakePackResult:
        del values
        raise ArgumentOutOfRangeException("UTC seconds out of range")

    set_column_extractor(failing_extractor)
    with pytest.raises(InvalidArgumentError, match="UTC seconds out of range"):
        client.recorded_values_columns("Plant.Flow", day, day + timedelta(hours=1))

    # convert.to_point_columns 直接呼び出しではフォールバックせず例外が伝わる
    af_values = AFValues()
    with pytest.raises(ArgumentOutOfRangeException):
        convert.to_point_columns("Plant.Flow", af_values)


class _StrictBuffer:
    """Buffer Protocol（__buffer__）のみを提供し、__iter__ が呼ばれたら失敗するテスト用バッファ。"""

    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __buffer__(self, flags: int) -> memoryview:
        del flags
        return memoryview(self._payload)

    def __iter__(self) -> object:
        raise AssertionError("__iter__ must not be called for Buffer Protocol objects")


def test_bridge_uses_buffer_protocol_directly_without_iterating() -> None:
    day = datetime(2025, 12, 31, tzinfo=UTC)
    flow = FakePoint(
        "Plant.Flow",
        PIPointType.Float64,
        events=(FakeEvent(day, 12.5), FakeEvent(day + timedelta(seconds=1), 25.0)),
    )
    register_server("PIDA01", (flow,), default=True)
    client = PIClient.connect("PIDA01")
    expected = client.recorded_values_columns("Plant.Flow", day, day + timedelta(minutes=1))

    def strict_buffer_extractor(values: object) -> _FakePackResult:
        packed = _pack_af_values(values)
        assert isinstance(packed.TimestampsUsBytes, bytes)
        assert isinstance(packed.ValuesBytes, bytes)
        assert isinstance(packed.QualitiesBytes, bytes)
        assert isinstance(packed.FlagsBytes, bytes)
        return _FakePackResult(
            Count=packed.Count,
            TimestampsUsBytes=_StrictBuffer(packed.TimestampsUsBytes),
            ValuesBytes=_StrictBuffer(packed.ValuesBytes),
            QualitiesBytes=_StrictBuffer(packed.QualitiesBytes),
            FlagsBytes=_StrictBuffer(packed.FlagsBytes),
        )

    set_column_extractor(strict_buffer_extractor)
    actual = client.recorded_values_columns("Plant.Flow", day, day + timedelta(minutes=1))
    assert actual == expected


def test_bridge_accepts_typed_arrays_and_mixed_buffer_iterable_fallback() -> None:
    import array

    day = datetime(2025, 12, 31, tzinfo=UTC)
    flow = FakePoint(
        "Plant.Flow",
        PIPointType.Float64,
        events=(FakeEvent(day, 3.5), FakeEvent(day + timedelta(seconds=2), 7.25)),
    )
    register_server("PIDA01", (flow,), default=True)
    client = PIClient.connect("PIDA01")
    expected = client.recorded_values_columns("Plant.Flow", day, day + timedelta(minutes=1))

    def typed_and_mixed_extractor(values: object) -> _FakePackResult:
        packed = _pack_af_values(values)
        assert isinstance(packed.TimestampsUsBytes, bytes)
        assert isinstance(packed.ValuesBytes, bytes)
        assert isinstance(packed.QualitiesBytes, bytes)
        assert isinstance(packed.FlagsBytes, bytes)
        ts_arr = array.array("q")
        ts_arr.frombytes(packed.TimestampsUsBytes)
        val_arr = array.array("d")
        val_arr.frombytes(packed.ValuesBytes)
        return _FakePackResult(
            Count=packed.Count,
            TimestampsUsBytes=ts_arr,
            ValuesBytes=val_arr,
            QualitiesBytes=list(packed.QualitiesBytes),
            FlagsBytes=_StrictBuffer(packed.FlagsBytes),
        )

    set_column_extractor(typed_and_mixed_extractor)
    actual = client.recorded_values_columns("Plant.Flow", day, day + timedelta(minutes=1))
    assert actual == expected


def test_bridge_rejects_non_iterable_and_non_contiguous_buffers() -> None:
    day = datetime(2025, 12, 31, tzinfo=UTC)
    flow = FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(day, 1.0),))
    register_server("PIDA01", (flow,), default=True)
    client = PIClient.connect("PIDA01")

    # int は bytes(123) でゼロバイト列に変換されてはならない
    def int_returning_extractor(values: object) -> _FakePackResult:
        del values
        return _FakePackResult(
            Count=1,
            TimestampsUsBytes=8,  # type: ignore[arg-type]
            ValuesBytes=b"\x00" * 8,
            QualitiesBytes=b"\x02",
            FlagsBytes=b"\x04",
        )

    set_column_extractor(int_returning_extractor)
    with pytest.raises(TypeError):
        client.recorded_values_columns("Plant.Flow", day, day + timedelta(minutes=1))

    # 非 C 連続 memoryview は bytes() にフォールバックせず BufferError のまま伝播する
    def non_contiguous_extractor(values: object) -> _FakePackResult:
        del values
        return _FakePackResult(
            Count=1,
            TimestampsUsBytes=memoryview(b"\x00" * 16)[::2],
            ValuesBytes=b"\x00" * 8,
            QualitiesBytes=b"\x02",
            FlagsBytes=b"\x04",
        )

    set_column_extractor(non_contiguous_extractor)
    with pytest.raises(BufferError):
        client.recorded_values_columns("Plant.Flow", day, day + timedelta(minutes=1))


# ---------------------------------------------------------------------------
# Step 3: CopyTo / CSR 複数タグ一括パック / 有界並列取得パイプライン統合テスト
# ---------------------------------------------------------------------------


class _NonBufferForbiddenIter:
    """Buffer Protocol 非対応かつ __iter__ 呼び出しを禁止するテスト用オブジェクト。

    pythonnet の Byte[] が Buffer Protocol 非対応でも CopyTo 経路で
    要素ごとの反復を一切行わないことを検証するために使う。
    """

    def __iter__(self) -> object:
        raise AssertionError("__iter__ must not be called when CopyTo is available")


class _FakeCopyToPackResult:
    """CopyTo（Marshal.Copy 相当）のみを提供する単一タグパック結果。"""

    def __init__(self, packed: _FakePackResult) -> None:
        assert isinstance(packed.TimestampsUsBytes, bytes)
        assert isinstance(packed.ValuesBytes, bytes)
        assert isinstance(packed.QualitiesBytes, bytes)
        assert isinstance(packed.FlagsBytes, bytes)
        self.Count = packed.Count
        self._ts = packed.TimestampsUsBytes
        self._val = packed.ValuesBytes
        self._q = packed.QualitiesBytes
        self._f = packed.FlagsBytes
        self.TimestampsUsBytes: Buffer | Iterable[int] = _NonBufferForbiddenIter()  # type: ignore[assignment]
        self.ValuesBytes: Buffer | Iterable[int] = _NonBufferForbiddenIter()  # type: ignore[assignment]
        self.QualitiesBytes: Buffer | Iterable[int] = _NonBufferForbiddenIter()  # type: ignore[assignment]
        self.FlagsBytes: Buffer | Iterable[int] = _NonBufferForbiddenIter()  # type: ignore[assignment]
        self.copy_to_calls = 0

    def CopyTo(self, ts_ptr: int, val_ptr: int, q_ptr: int, f_ptr: int) -> None:
        self.copy_to_calls += 1
        if self.Count == 0:
            return
        ctypes.memmove(ts_ptr, self._ts, len(self._ts))
        ctypes.memmove(val_ptr, self._val, len(self._val))
        ctypes.memmove(q_ptr, self._q, len(self._q))
        ctypes.memmove(f_ptr, self._f, len(self._f))


class _FakeBatchPackResult:
    """C# の BatchColumnPackResult と同じ契約を持つテスト用バッチ結果。"""

    def __init__(
        self,
        *,
        window_index: int,
        point_names: list[str],
        offsets: bytes,
        timestamps: bytes,
        values: bytes,
        qualities: bytes,
        flags: bytes,
        error_point_names: list[str],
        error_messages: list[str],
        total_events: int,
        mode: str = "buffer",
    ) -> None:
        self.WindowIndex = window_index
        self.TagCount = len(point_names)
        self.TotalEventCount = total_events
        self.PointNames = point_names
        self.ErrorPointNames = error_point_names
        self.ErrorMessages = error_messages
        self._offsets = offsets
        self._ts = timestamps
        self._val = values
        self._q = qualities
        self._f = flags
        self.copy_to_calls = 0
        self.last_copy_to_ptrs: tuple[int, int, int, int, int] | None = None

        if mode == "buffer":
            self.OffsetsBytes: Buffer | Iterable[int] = _StrictBuffer(offsets)
            self.TimestampsUsBytes: Buffer | Iterable[int] = _StrictBuffer(timestamps)
            self.ValuesBytes: Buffer | Iterable[int] = _StrictBuffer(values)
            self.QualitiesBytes: Buffer | Iterable[int] = _StrictBuffer(qualities)
            self.FlagsBytes: Buffer | Iterable[int] = _StrictBuffer(flags)
        elif mode == "list":
            self.OffsetsBytes = list(offsets)
            self.TimestampsUsBytes = list(timestamps)
            self.ValuesBytes = list(values)
            self.QualitiesBytes = list(qualities)
            self.FlagsBytes = list(flags)
        elif mode == "copy_to":
            self.OffsetsBytes = _NonBufferForbiddenIter()  # type: ignore[assignment]
            self.TimestampsUsBytes = _NonBufferForbiddenIter()  # type: ignore[assignment]
            self.ValuesBytes = _NonBufferForbiddenIter()  # type: ignore[assignment]
            self.QualitiesBytes = _NonBufferForbiddenIter()  # type: ignore[assignment]
            self.FlagsBytes = _NonBufferForbiddenIter()  # type: ignore[assignment]
        else:
            raise ValueError(f"unsupported mode: {mode}")

        if mode == "copy_to":
            self.CopyTo = self._copy_to  # type: ignore[method-assign]

    def _copy_to(self, offsets_ptr: int, ts_ptr: int, val_ptr: int, q_ptr: int, f_ptr: int) -> None:
        self.copy_to_calls += 1
        self.last_copy_to_ptrs = (offsets_ptr, ts_ptr, val_ptr, q_ptr, f_ptr)
        ctypes.memmove(offsets_ptr, self._offsets, len(self._offsets))
        if self.TotalEventCount == 0:
            return
        ctypes.memmove(ts_ptr, self._ts, len(self._ts))
        ctypes.memmove(val_ptr, self._val, len(self._val))
        ctypes.memmove(q_ptr, self._q, len(self._q))
        ctypes.memmove(f_ptr, self._f, len(self._f))


def _build_fake_batch(
    window_index: int,
    items: list[AFValues],
    *,
    mode: str = "buffer",
) -> _FakeBatchPackResult:
    point_names: list[str] = []
    offsets_list: list[int] = [0]
    ts_parts: list[bytes] = []
    val_parts: list[bytes] = []
    q_parts: list[bytes] = []
    f_parts: list[bytes] = []
    err_names: list[str] = []
    err_msgs: list[str] = []
    total = 0

    for values in items:
        err = convert.wrapped_error(values)
        if err is not None:
            err_names.append(err.point_name)
            err_msgs.append(err.message)
            continue
        packed = _pack_af_values(values)
        assert isinstance(packed.TimestampsUsBytes, bytes)
        assert isinstance(packed.ValuesBytes, bytes)
        assert isinstance(packed.QualitiesBytes, bytes)
        assert isinstance(packed.FlagsBytes, bytes)
        point_names.append(convert.point_name(values))
        ts_parts.append(packed.TimestampsUsBytes)
        val_parts.append(packed.ValuesBytes)
        q_parts.append(packed.QualitiesBytes)
        f_parts.append(packed.FlagsBytes)
        total += packed.Count
        offsets_list.append(total)

    offsets_bytes = b"".join(struct.pack("<Q", offset) for offset in offsets_list)
    return _FakeBatchPackResult(
        window_index=window_index,
        point_names=point_names,
        offsets=offsets_bytes,
        timestamps=b"".join(ts_parts),
        values=b"".join(val_parts),
        qualities=b"".join(q_parts),
        flags=b"".join(f_parts),
        error_point_names=err_names,
        error_messages=err_msgs,
        total_events=total,
        mode=mode,
    )


class _FakeBatchReader:
    """IEnumerable<AFValues> を max_tags / max_events で CSR バッチ化するテスト用リーダー。"""

    def __init__(
        self,
        stream: Iterable[AFValues],
        max_tags: int,
        max_events: int,
        *,
        window_index: int = 0,
        mode: str = "buffer",
    ) -> None:
        self._iter: Iterator[AFValues] | None = iter(stream)
        self._max_tags = max_tags
        self._max_events = max_events
        self._window_index = window_index
        self._mode = mode
        self._pending: AFValues | None = None
        self.disposed = False
        self.dispose_calls = 0
        self.batches_emitted = 0

    def ReadNextBatch(self) -> BatchColumnPackResultProtocol | None:
        if self._iter is None:
            return None
        group: list[AFValues] = []
        tag_count = 0
        event_count = 0
        while True:
            if self._pending is not None:
                item = self._pending
                self._pending = None
            else:
                try:
                    item = next(self._iter)
                except StopIteration:
                    self._iter = None
                    break
            item_events = 0 if convert.wrapped_error(item) is not None else item.Count
            if group and (
                tag_count >= self._max_tags or event_count + item_events > self._max_events
            ):
                self._pending = item
                break
            group.append(item)
            tag_count += 1
            event_count += item_events
            if tag_count >= self._max_tags or event_count >= self._max_events:
                break
        if not group:
            return None
        self.batches_emitted += 1
        return _build_fake_batch(self._window_index, group, mode=self._mode)

    def Dispose(self) -> None:
        self.disposed = True
        self.dispose_calls += 1


class _PrebuiltBatchReader:
    """事前生成したバッチ列（または例外）を順に返すテスト用リーダー。"""

    def __init__(self, steps: Iterable[BatchColumnPackResultProtocol | Exception]) -> None:
        self._steps = iter(steps)
        self.dispose_calls = 0

    def ReadNextBatch(self) -> BatchColumnPackResultProtocol | None:
        try:
            step = next(self._steps)
        except StopIteration:
            return None
        if isinstance(step, Exception):
            raise step
        return step

    def Dispose(self) -> None:
        self.dispose_calls += 1


@dataclass
class _ParallelCallRecord:
    method: str
    point_count: int
    range_count: int
    ranges_is_net_list: bool
    page_type: object
    page_size: int
    timeout_seconds: float
    max_concurrency: int
    queue_capacity: int
    batch_max_tags: int
    batch_max_events: int


class _FakeParallelFetcher:
    """ParallelBatchFetcher の契約を疑似 AF SDK 上で再現するテスト用フェッチャー。"""

    def __init__(self, *, mode: str = "buffer", batch_tags: int = 2) -> None:
        self.mode = mode
        self.batch_tags = batch_tags
        self.calls: list[_ParallelCallRecord] = []
        self.readers: list[_PrebuiltBatchReader] = []

    def _build_reader(
        self,
        method: str,
        points: object,
        time_ranges: object,
        fetch_window: object,
        page_type: object,
        page_size: int,
        timeout_seconds: float,
        max_concurrency: int,
        queue_capacity: int,
        batch_max_tags: int,
        batch_max_events: int,
    ) -> BatchReaderProtocol:
        assert isinstance(points, PIPointList)
        ranges_list = list(time_ranges)  # type: ignore[call-overload]
        self.calls.append(
            _ParallelCallRecord(
                method=method,
                point_count=points.Count,
                range_count=len(ranges_list),
                ranges_is_net_list=isinstance(time_ranges, List),
                page_type=page_type,
                page_size=page_size,
                timeout_seconds=timeout_seconds,
                max_concurrency=max_concurrency,
                queue_capacity=queue_capacity,
                batch_max_tags=batch_max_tags,
                batch_max_events=batch_max_events,
            )
        )
        assert callable(fetch_window)
        batches: list[BatchColumnPackResultProtocol] = []
        for w_idx, af_range in enumerate(ranges_list):
            assert isinstance(af_range, AFTimeRange)
            assert isinstance(page_type, PIPageType)
            paging = PIPagingConfiguration(page_type, page_size)
            stream = list(fetch_window(points, af_range, paging))
            for i in range(0, len(stream), self.batch_tags):
                batches.append(
                    _build_fake_batch(w_idx, stream[i : i + self.batch_tags], mode=self.mode)
                )
        reader = _PrebuiltBatchReader(batches)
        self.readers.append(reader)
        return reader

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
    ) -> BatchReaderProtocol:
        return self._build_reader(
            "recorded",
            points,
            time_ranges,
            lambda pts, r, paging: pts.RecordedValues(
                r, boundary_type, filter_expression, include_filtered_values, paging, max_count
            ),
            page_type,
            page_size,
            operation_timeout_seconds,
            max_concurrency,
            queue_capacity,
            batch_max_tags,
            batch_max_events,
        )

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
    ) -> BatchReaderProtocol:
        return self._build_reader(
            "interpolated",
            points,
            time_ranges,
            lambda pts, r, paging: pts.InterpolatedValues(
                r, interval, filter_expression, include_filtered_values, paging
            ),
            page_type,
            page_size,
            operation_timeout_seconds,
            max_concurrency,
            queue_capacity,
            batch_max_tags,
            batch_max_events,
        )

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
    ) -> BatchReaderProtocol:
        return self._build_reader(
            "plot",
            points,
            time_ranges,
            lambda pts, r, paging: pts.PlotValues(r, intervals, paging),
            page_type,
            page_size,
            operation_timeout_seconds,
            max_concurrency,
            queue_capacity,
            batch_max_tags,
            batch_max_events,
        )


def _assert_columns_equal(actual: PointColumns, expected: PointColumns) -> None:
    assert actual.point_name == expected.point_name
    assert len(actual) == len(expected)
    assert actual.timestamps_us.tolist() == expected.timestamps_us.tolist()
    assert actual.qualities.tolist() == expected.qualities.tolist()
    assert actual.flags.tolist() == expected.flags.tolist()
    for a_val, e_val in zip(actual.values.tolist(), expected.values.tolist(), strict=True):
        if math.isnan(e_val):
            assert math.isnan(a_val)
        else:
            assert a_val == e_val


def test_load_bridge_v050_compat_step3_and_atomic_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dll = tmp_path / "AfsdkWrapper.Bridge.dll"
    dll.write_bytes(b"")
    monkeypatch.setitem(sys.modules, "clr", _Clr())
    monkeypatch.setitem(sys.modules, "System.IO", _SystemIO())
    monkeypatch.setattr(sys, "path", list(sys.path))

    # v0.5.0 互換 DLL（ExtractColumns のみ）
    _install_fake_bridge_module(monkeypatch, _pack_af_values)
    assert load_bridge(dll) is True
    assert is_bridge_loaded() is True
    assert is_batch_bridge_loaded() is False
    assert is_parallel_bridge_loaded() is False

    # Step 3 DLL（ExtractColumns + OpenBatchStream + ParallelBatchFetcher）
    fetcher = _FakeParallelFetcher()

    def open_batch(stream: object, max_tags: int, max_events: int) -> BatchReaderProtocol:
        return _FakeBatchReader(stream, max_tags, max_events)  # type: ignore[arg-type]

    bridge_mod = _install_fake_bridge_module(monkeypatch, _pack_af_values)
    bridge_mod.ColumnExtractor.OpenBatchStream = staticmethod(open_batch)  # type: ignore[attr-defined]
    bridge_mod.ParallelBatchFetcher = fetcher  # type: ignore[attr-defined]

    assert load_bridge(dll) is True
    assert is_bridge_loaded() is True
    assert is_batch_bridge_loaded() is True
    assert is_parallel_bridge_loaded() is True
    assert get_batch_stream_opener() is open_batch
    assert get_parallel_fetcher() is fetcher

    # 後続の失敗ロードで 3 フックすべてが破壊されない（原子性）
    monkeypatch.setitem(sys.modules, "AfsdkWrapper.Bridge", None)
    assert load_bridge(dll) is False
    assert get_column_extractor() is _pack_af_values
    assert get_batch_stream_opener() is open_batch
    assert get_parallel_fetcher() is fetcher

    reset_bridge()
    assert is_bridge_loaded() is False
    assert is_batch_bridge_loaded() is False
    assert is_parallel_bridge_loaded() is False


def test_bridge_copy_to_single_and_empty() -> None:
    day = datetime(2025, 12, 31, tzinfo=UTC)
    end = day + timedelta(hours=6)
    flow = FakePoint(
        "Plant.Flow",
        PIPointType.Float64,
        events=(
            FakeEvent(day, 10.5),
            FakeEvent(
                day + timedelta(hours=1),
                20.25,
                status=AFValueStatus.Good | AFValueStatus.Substituted,
            ),
            FakeEvent.system_state(day + timedelta(hours=2), "I/O Timeout"),
        ),
    )
    empty = FakePoint("Plant.Empty", PIPointType.Float64, events=())
    register_server("PIDA01", (flow, empty), default=True)
    client = PIClient.connect("PIDA01")

    expected_flow = client.recorded_values_columns("Plant.Flow", day, end)
    expected_empty = client.recorded_values_columns("Plant.Empty", day, end)

    packs: list[_FakeCopyToPackResult] = []

    def copy_to_extractor(values: object) -> _FakeCopyToPackResult:
        pack = _FakeCopyToPackResult(_pack_af_values(values))
        packs.append(pack)
        return pack

    set_column_extractor(copy_to_extractor)
    actual_flow = client.recorded_values_columns("Plant.Flow", day, end)
    actual_empty = client.recorded_values_columns("Plant.Empty", day, end)

    _assert_columns_equal(actual_flow, expected_flow)
    _assert_columns_equal(actual_empty, expected_empty)
    assert packs[0].copy_to_calls == 1
    # 0 件時は CopyTo すら呼ばずに空 PointColumns を返す
    assert packs[1].copy_to_calls == 0


@pytest.mark.parametrize("mode", ["buffer", "copy_to", "list"])
def test_decode_batch_pack_direct_copy_to_and_iterable_fallback(mode: str) -> None:
    day = datetime(2025, 12, 31, tzinfo=UTC)
    end = day + timedelta(hours=4)
    p1 = FakePoint(
        "Plant.A",
        PIPointType.Float64,
        events=(
            FakeEvent(day, 1.5),
            FakeEvent.system_state(day + timedelta(hours=1), "I/O Timeout"),
        ),
    )
    p2 = FakePoint("Plant.Empty", PIPointType.Float64, events=())
    p3 = FakePoint("Plant.Broken", PIPointType.Float64, error="archive offline")
    register_server("PIDA01", (p1, p2, p3), default=True)
    client = PIClient.connect("PIDA01")
    expected = client.recorded_values_columns(["Plant.A", "Plant.Empty", "Plant.Broken"], day, end)

    resolved = client.resolve_points(["Plant.A", "Plant.Empty", "Plant.Broken"])
    paging = PIPagingConfiguration(PIPageType.TagCount, 100)
    raw_items = list(
        resolved._point_list.RecordedValues(  # noqa: SLF001
            convert.to_af_time_range(day, end),
            convert.to_af_boundary_type(convert.BoundaryType.INSIDE),
            None,
            False,
            paging,
            0,
        )
    )
    batch = _build_fake_batch(0, raw_items, mode=mode)
    columns, errors = decode_batch_pack(batch)
    assert len(columns) == 2
    assert isinstance(expected[0], PointColumns)
    assert isinstance(expected[1], PointColumns)
    _assert_columns_equal(columns[0], expected[0])
    _assert_columns_equal(columns[1], expected[1])
    assert errors == (PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive offline"),)
    if mode == "copy_to":
        assert batch.copy_to_calls == 1

    # TotalEventCount == 0（空タグ＋エラーのみ）の CopyTo でも 0 ポインタ渡しで安全に動作する
    empty_batch = _build_fake_batch(0, [raw_items[1], raw_items[2]], mode=mode)
    empty_cols, empty_errs = decode_batch_pack(empty_batch)
    assert len(empty_cols) == 1
    assert len(empty_cols[0]) == 0
    assert empty_cols[0].point_name == "Plant.Empty"
    assert empty_errs == (PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive offline"),)
    if mode == "copy_to":
        assert empty_batch.copy_to_calls == 1
        assert empty_batch.last_copy_to_ptrs is not None
        assert empty_batch.last_copy_to_ptrs[0] != 0
        assert empty_batch.last_copy_to_ptrs[1:] == (0, 0, 0, 0)


@pytest.mark.parametrize("mode", ["buffer", "copy_to"])
def test_csr_batch_stream_integration_and_early_close(mode: str) -> None:
    day = datetime(2026, 1, 1, tzinfo=UTC)
    end = day + timedelta(hours=4)
    p_a = FakePoint(
        "Plant.A",
        PIPointType.Float64,
        events=tuple(FakeEvent(day + timedelta(minutes=20 * i), float(i)) for i in range(13)),
    )
    p_b = FakePoint(
        "Plant.B",
        PIPointType.Float64,
        events=(FakeEvent(day + timedelta(hours=1), 100.0),),
    )
    p_err = FakePoint("Plant.Err", PIPointType.Float64, error="no read access")
    p_empty = FakePoint("Plant.Empty", PIPointType.Float64, events=())
    register_server("PIDA01", (p_a, p_b, p_err, p_empty), default=True)
    client = PIClient.connect("PIDA01")
    tags = ["Plant.A", "Plant.Missing", "Plant.B", "Plant.Err", "Plant.Empty"]

    expected_rec = client.recorded_values_columns(tags, day, end)
    expected_rec_win = client.recorded_values_columns(
        tags, day, end, window=timedelta(hours=2), chunk_max_count=3
    )
    expected_int = client.interpolated_values_columns(tags, day, end, timedelta(hours=1))
    expected_plot = client.plot_values_columns(tags, day, end, 4)

    readers: list[_FakeBatchReader] = []

    def batch_opener(stream: object, max_tags: int, max_events: int) -> BatchReaderProtocol:
        del max_tags, max_events
        reader = _FakeBatchReader(stream, max_tags=2, max_events=5, mode=mode)  # type: ignore[arg-type]
        readers.append(reader)
        return reader

    set_batch_stream_opener(batch_opener)
    assert is_batch_bridge_loaded() is True

    assert client.recorded_values_columns(tags, day, end) == expected_rec
    assert (
        client.recorded_values_columns(tags, day, end, window=timedelta(hours=2), chunk_max_count=3)
        == expected_rec_win
    )
    assert client.interpolated_values_columns(tags, day, end, timedelta(hours=1)) == expected_int
    assert client.plot_values_columns(tags, day, end, 4) == expected_plot
    assert all(r.disposed for r in readers)
    assert any(r.batches_emitted >= 2 for r in readers)

    # iter_*_columns を途中で close() したとき、即座に reader.Dispose() が呼ばれる
    readers.clear()
    it = client.iter_recorded_values_columns(tags, day, end)
    first = next(it)
    assert isinstance(first, PointColumns)
    assert len(readers) == 1
    assert readers[0].disposed is False
    it.close()
    assert readers[0].disposed is True
    assert readers[0].dispose_calls == 1


def test_csr_batch_stream_translates_operation_canceled_paging_error() -> None:
    day = datetime(2026, 1, 1, tzinfo=UTC)
    end = day + timedelta(hours=1)
    p_a = FakePoint("Plant.A", PIPointType.Float64, events=(FakeEvent(day, 1.0),))
    register_server("PIDA01", (p_a,), default=True)
    register_server(
        "PIDA_ERR",
        (p_a,),
        bulk_error=PIException("server timeout during paging"),
    )
    client = PIClient.connect("PIDA_ERR")

    readers: list[_FakeBatchReader] = []

    def batch_opener(stream: object, max_tags: int, max_events: int) -> BatchReaderProtocol:
        reader = _FakeBatchReader(stream, max_tags, max_events)  # type: ignore[arg-type]
        readers.append(reader)
        return reader

    set_batch_stream_opener(batch_opener)
    with pytest.raises(PointDataError, match="server timeout during paging"):
        client.recorded_values_columns(["Plant.A"], day, end)
    assert len(readers) == 1
    assert readers[0].disposed is True


def test_parallel_max_concurrency_validation_and_fallback_without_bridge() -> None:
    day = datetime(2026, 1, 1, tzinfo=UTC)
    end = day + timedelta(hours=2)
    p_a = FakePoint("Plant.A", PIPointType.Float64, events=(FakeEvent(day, 1.0),))
    register_server("PIDA01", (p_a,), default=True)
    client = PIClient.connect("PIDA01")

    for bad in (0, -1, MAX_CONCURRENCY + 1):
        with pytest.raises(InvalidArgumentError):
            client.recorded_values_columns(["Plant.A"], day, end, max_concurrency=bad)
        with pytest.raises(InvalidArgumentError):
            client.iter_recorded_values_columns(["Plant.A"], day, end, max_concurrency=bad)
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_columns(
                ["Plant.A"], day, end, timedelta(hours=1), max_concurrency=bad
            )
        with pytest.raises(InvalidArgumentError):
            client.iter_interpolated_values_columns(
                ["Plant.A"], day, end, timedelta(hours=1), max_concurrency=bad
            )
        with pytest.raises(InvalidArgumentError):
            client.plot_values_columns(["Plant.A"], day, end, 4, max_concurrency=bad)
        with pytest.raises(InvalidArgumentError):
            client.iter_plot_values_columns(["Plant.A"], day, end, 4, max_concurrency=bad)

    # 並列ブリッジ未導入時は max_concurrency=4 でも直列フォールバックで一致する
    assert is_parallel_bridge_loaded() is False
    expected = client.recorded_values_columns(["Plant.A"], day, end)
    assert client.recorded_values_columns(["Plant.A"], day, end, max_concurrency=4) == expected
    assert (
        client.recorded_values_columns(
            ["Plant.A"], day, end, window=timedelta(hours=1), max_concurrency=4
        )
        == expected
    )


def test_parallel_non_windowed_bulk_lazy_open_and_early_close() -> None:
    day = datetime(2026, 1, 1, tzinfo=UTC)
    end = day + timedelta(hours=4)
    p_a = FakePoint(
        "Plant.A",
        PIPointType.Float64,
        events=(FakeEvent(day, 1.0), FakeEvent(day + timedelta(hours=2), 2.0)),
    )
    p_b = FakePoint(
        "Plant.B",
        PIPointType.Float64,
        events=(FakeEvent(day + timedelta(hours=1), 10.0),),
    )
    p_c = FakePoint("Plant.C", PIPointType.Float64, error="bad point")
    register_server("PIDA01", (p_a, p_b, p_c), default=True)
    client = PIClient.connect(
        "PIDA01",
        page_size=50_000,
        page_type=PageType.EVENT_COUNT,
        operation_timeout=timedelta(seconds=45),
    )
    resolved = client.resolve_points(["Plant.A", "Plant.Missing", "Plant.B", "Plant.C"])

    expected_rec = client.recorded_values_columns(resolved, day, end)
    expected_int = client.interpolated_values_columns(resolved, day, end, timedelta(hours=1))
    expected_plot = client.plot_values_columns(resolved, day, end, 4)

    fetcher = _FakeParallelFetcher(mode="copy_to", batch_tags=1)
    set_parallel_fetcher(fetcher)

    assert client.recorded_values_columns(resolved, day, end, max_concurrency=4) == expected_rec
    assert (
        client.interpolated_values_columns(
            resolved, day, end, timedelta(hours=1), max_concurrency=3
        )
        == expected_int
    )
    assert client.plot_values_columns(resolved, day, end, 4, max_concurrency=2) == expected_plot

    assert [c.method for c in fetcher.calls] == ["recorded", "interpolated", "plot"]
    rec_call = fetcher.calls[0]
    assert rec_call.point_count == 3
    assert rec_call.range_count == 1
    assert rec_call.ranges_is_net_list is True
    assert rec_call.page_type == PIPageType.EventCount
    assert rec_call.page_size == 50_000
    assert rec_call.timeout_seconds == pytest.approx(45.0)
    assert rec_call.max_concurrency == 4
    assert rec_call.queue_capacity == 8
    assert all(r.dispose_calls == 1 for r in fetcher.readers)

    # iter_*_columns は呼び出し時点では Open*Parallel を起動せず（遅延起動）、close() で即時 Dispose
    fetcher.calls.clear()
    fetcher.readers.clear()
    for name, iterator in (
        (
            "recorded",
            client.iter_recorded_values_columns(
                resolved,
                day,
                end,
                page_type=PageType.TAG_COUNT,
                page_size=10,
                operation_timeout=timedelta(seconds=12),
                max_concurrency=4,
            ),
        ),
        (
            "interpolated",
            client.iter_interpolated_values_columns(
                resolved, day, end, timedelta(hours=1), max_concurrency=4
            ),
        ),
        (
            "plot",
            client.iter_plot_values_columns(resolved, day, end, 4, max_concurrency=4),
        ),
    ):
        before = len(fetcher.calls)
        # まだ起動されていない
        assert len(fetcher.calls) == before
        first_item = next(iterator)
        assert isinstance(first_item, PointColumns)
        assert len(fetcher.calls) == before + 1
        assert fetcher.calls[-1].method == name
        assert fetcher.readers[-1].dispose_calls == 0
        iterator.close()
        assert fetcher.readers[-1].dispose_calls == 1

    assert fetcher.calls[0].page_type == PIPageType.TagCount
    assert fetcher.calls[0].page_size == 10
    assert fetcher.calls[0].timeout_seconds == pytest.approx(12.0)


@pytest.mark.parametrize("descending", [False, True])
def test_parallel_windowed_and_chunked_recorded_matches_sequential(descending: bool) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)

    def at(minutes: int) -> datetime:
        return base + timedelta(minutes=minutes)

    dense_events = (
        FakeEvent(at(0), 1.0),
        FakeEvent(at(10), 2.0),
        FakeEvent(at(20), 3.0),
        FakeEvent(at(30), 4.0),
        FakeEvent(at(30), 4.5, AFValueStatus.Good | AFValueStatus.Substituted),
        FakeEvent.system_state(at(30), "I/O Timeout"),
        FakeEvent(at(40), 5.0),
        FakeEvent(at(50), 6.0),
        FakeEvent(at(50), 6.5),
        FakeEvent(at(60), 7.0),
        FakeEvent(at(60), 7.5),
        FakeEvent(at(70), 8.0),
        FakeEvent(at(90), 9.0),
        FakeEvent(at(100), 10.0),
        FakeEvent(at(120), 11.0),
    )
    sparse_events = (
        FakeEvent(at(15), 100.0),
        FakeEvent(at(60), 200.0),
        FakeEvent(at(105), 300.0),
    )
    p_dense = FakePoint("Plant.Dense", PIPointType.Float64, events=dense_events)
    p_sparse = FakePoint("Plant.Sparse", PIPointType.Float64, events=sparse_events)
    p_err = FakePoint("Plant.Err", PIPointType.Float64, error="broken archive")
    register_server("PIDA01", (p_dense, p_sparse, p_err), default=True)
    client = PIClient.connect("PIDA01")

    start, end = (at(120), at(0)) if descending else (at(0), at(120))
    window = timedelta(minutes=30)
    tags = ["Plant.Dense", "Plant.Missing", "Plant.Sparse", "Plant.Err"]

    expected_single = client.recorded_values_columns(
        "Plant.Dense", start, end, window=window, chunk_max_count=4
    )
    expected_bulk = client.recorded_values_columns(
        tags, start, end, window=window, chunk_max_count=4
    )

    fetcher = _FakeParallelFetcher(mode="copy_to", batch_tags=1)
    set_parallel_fetcher(fetcher)

    actual_single = client.recorded_values_columns(
        "Plant.Dense", start, end, window=window, chunk_max_count=4, max_concurrency=4
    )
    _assert_columns_equal(actual_single, expected_single)
    assert fetcher.calls[-1].range_count == 4

    actual_bulk = client.recorded_values_columns(
        tags, start, end, window=window, chunk_max_count=4, max_concurrency=4
    )
    assert len(actual_bulk) == len(expected_bulk)
    for actual_item, expected_item in zip(actual_bulk, expected_bulk, strict=True):
        if isinstance(expected_item, PointColumns):
            assert isinstance(actual_item, PointColumns)
            _assert_columns_equal(actual_item, expected_item)
        else:
            assert actual_item == expected_item

    # 単一タグの DATA_ERROR は PointDataError へ変換される
    with pytest.raises(PointDataError, match="broken archive"):
        client.recorded_values_columns("Plant.Err", start, end, window=window, max_concurrency=4)

    # 単一タグで window なし（1 窓のみ）は並列フェッチャーを呼ばない
    calls_before = len(fetcher.calls)
    single_no_win = client.recorded_values_columns(
        "Plant.Sparse", start, end, chunk_max_count=2, max_concurrency=4
    )
    assert len(fetcher.calls) == calls_before
    assert len(single_no_win) == 3

    # iter_recorded_values_columns（window 付き）を途中 close() すると即 Dispose()
    fetcher.readers.clear()
    it = client.iter_recorded_values_columns(
        tags, start, end, window=window, chunk_max_count=4, max_concurrency=4
    )
    _ = next(it)
    assert fetcher.readers[0].dispose_calls == 0
    it.close()
    assert fetcher.readers[0].dispose_calls == 1


@pytest.mark.parametrize("descending", [False, True])
def test_parallel_windowed_interpolated_matches_sequential(descending: bool) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)

    def at(minutes: int) -> datetime:
        return base + timedelta(minutes=minutes)

    p_a = FakePoint(
        "Plant.A",
        PIPointType.Float64,
        events=(FakeEvent(at(0), 0.0), FakeEvent(at(120), 120.0)),
    )
    p_b = FakePoint(
        "Plant.B",
        PIPointType.Float64,
        events=(FakeEvent(at(0), 10.0), FakeEvent(at(120), 130.0)),
    )
    p_err = FakePoint("Plant.Err", PIPointType.Float64, error="interp error")
    register_server("PIDA01", (p_a, p_b, p_err), default=True)
    client = PIClient.connect("PIDA01")

    start, end = (at(120), at(0)) if descending else (at(0), at(120))
    interval = timedelta(minutes=-15) if descending else timedelta(minutes=15)
    window = timedelta(minutes=30)
    tags = ["Plant.A", "Plant.Missing", "Plant.B", "Plant.Err"]

    expected_single = client.interpolated_values_columns(
        "Plant.A", start, end, interval, window=window
    )
    expected_bulk = client.interpolated_values_columns(tags, start, end, interval, window=window)

    fetcher = _FakeParallelFetcher(mode="buffer", batch_tags=1)
    set_parallel_fetcher(fetcher)

    actual_single = client.interpolated_values_columns(
        "Plant.A", start, end, interval, window=window, max_concurrency=4
    )
    _assert_columns_equal(actual_single, expected_single)

    actual_bulk = client.interpolated_values_columns(
        tags, start, end, interval, window=window, max_concurrency=4
    )
    assert actual_bulk == expected_bulk

    with pytest.raises(PointDataError, match="interp error"):
        client.interpolated_values_columns(
            "Plant.Err", start, end, interval, window=window, max_concurrency=4
        )
    assert all(r.dispose_calls == 1 for r in fetcher.readers)


def test_parallel_aggregate_exception_translation_and_dispose() -> None:
    day = datetime(2026, 1, 1, tzinfo=UTC)
    end = day + timedelta(hours=1)
    p_a = FakePoint("Plant.A", PIPointType.Float64, events=(FakeEvent(day, 1.0),))
    register_server("PIDA01", (p_a,), default=True)
    client = PIClient.connect("PIDA01")

    class _ErrorParallelFetcher(_FakeParallelFetcher):
        def __init__(self, exc: Exception) -> None:
            super().__init__()
            self._exc = exc

        def OpenRecordedParallel(self, *args: object) -> BatchReaderProtocol:
            del args
            reader = _PrebuiltBatchReader([self._exc])
            self.readers.append(reader)
            return reader

    # 内部例外がすべて ArgumentException / FormatException なら InvalidArgumentError
    arg_fetcher = _ErrorParallelFetcher(
        AggregateException(
            "invalid args",
            (ArgumentException("bad filter"), FormatException("bad time")),
        )
    )
    set_parallel_fetcher(arg_fetcher)
    with pytest.raises(InvalidArgumentError, match="bad filter"):
        client.recorded_values_columns(["Plant.A"], day, end, max_concurrency=2)
    assert arg_fetcher.readers[0].dispose_calls == 1

    # PIException を含む AggregateException は PointDataError
    pi_fetcher = _ErrorParallelFetcher(
        AggregateException(
            "parallel failure",
            (ArgumentException("minor"), PIException("[-11091] ArcMaxCollect exceeded")),
        )
    )
    set_parallel_fetcher(pi_fetcher)
    with pytest.raises(PointDataError, match="ArcMaxCollect"):
        list(client.iter_recorded_values_columns(["Plant.A"], day, end, max_concurrency=2))
    assert pi_fetcher.readers[0].dispose_calls == 1

    # OperationCanceledException 単体も PointDataError
    cancel_fetcher = _ErrorParallelFetcher(OperationCanceledException("operation canceled"))
    set_parallel_fetcher(cancel_fetcher)
    with pytest.raises(PointDataError, match="operation canceled"):
        client.recorded_values_columns(["Plant.A"], day, end, max_concurrency=2)
    assert cancel_fetcher.readers[0].dispose_calls == 1


def test_bridge_generators_do_not_open_readers_until_first_next() -> None:
    from afsdk_wrapper.adapters import bridge as bridge_mod

    day = datetime(2026, 1, 1, tzinfo=UTC)
    end = day + timedelta(hours=2)
    p_a = FakePoint("Plant.A", PIPointType.Float64, events=(FakeEvent(day, 1.0),))
    register_server("PIDA01", (p_a,), default=True)
    client = PIClient.connect("PIDA01")
    resolved = client.resolve_points(["Plant.A"])

    opened_batch: list[_FakeBatchReader] = []

    def batch_opener(stream: object, max_tags: int, max_events: int) -> BatchReaderProtocol:
        reader = _FakeBatchReader(stream, max_tags, max_events)  # type: ignore[arg-type]
        opened_batch.append(reader)
        return reader

    set_batch_stream_opener(batch_opener)
    bridge_mod.set_summaries_stream_opener(batch_opener)
    bridge_mod.set_summary_stream_opener(batch_opener)
    fetcher = _FakeParallelFetcher()
    set_parallel_fetcher(fetcher)

    # 生成して next() を呼ばずに close() した場合、リーダーもスレッドも一切生成されない
    gen_batch = bridge_mod.iter_batch_stream_results([])
    assert gen_batch is not None
    assert opened_batch == []
    gen_batch.close()
    assert opened_batch == []

    gen_summaries = bridge_mod.iter_summaries_batch_stream_results([])
    assert gen_summaries is not None
    assert opened_batch == []
    gen_summaries.close()

    gen_summary = bridge_mod.iter_summary_batch_stream_results([])
    assert gen_summary is not None
    assert opened_batch == []
    gen_summary.close()

    af_ranges = convert.to_af_time_range_list((convert.to_af_time_range(day, end),))
    gen_parallel = bridge_mod.iter_parallel_recorded(
        resolved._point_list,  # noqa: SLF001
        af_ranges,
        convert.to_af_boundary_type(convert.BoundaryType.INSIDE),
        None,
        False,
        0,
        PIPageType.TagCount,
        100,
        0.0,
        2,
    )
    assert gen_parallel is not None
    assert fetcher.calls == []
    assert fetcher.readers == []
    gen_parallel.close()
    assert fetcher.calls == []
    assert fetcher.readers == []


def test_parallel_iterator_falls_back_to_serial_if_bridge_reset_before_iteration() -> None:
    day = datetime(2026, 1, 1, tzinfo=UTC)
    end = day + timedelta(hours=2)
    p_a = FakePoint(
        "Plant.A",
        PIPointType.Float64,
        events=(FakeEvent(day, 1.0), FakeEvent(day + timedelta(hours=1), 2.0)),
    )
    register_server("PIDA01", (p_a,), default=True)
    client = PIClient.connect("PIDA01")
    expected_rec = client.recorded_values_columns(["Plant.A"], day, end)
    expected_win = client.recorded_values_columns("Plant.A", day, end, window=timedelta(hours=1))
    expected_interp = client.interpolated_values_columns(
        ["Plant.A"], day, end, timedelta(hours=1), window=timedelta(hours=1)
    )

    set_parallel_fetcher(_FakeParallelFetcher())
    it_bulk = client.iter_recorded_values_columns(["Plant.A"], day, end, max_concurrency=2)
    it_single_win = client.iter_recorded_values_columns(
        "Plant.A", day, end, window=timedelta(hours=1), max_concurrency=2
    )
    it_interp_win = client.iter_interpolated_values_columns(
        ["Plant.A"], day, end, timedelta(hours=1), window=timedelta(hours=1), max_concurrency=2
    )

    # イテレータ作成後、最初の next() の前に並列ブリッジが解除されても直列へフォールバックする
    set_parallel_fetcher(None)
    assert tuple(it_bulk) == expected_rec
    single_chunks = list(it_single_win)
    assert sum(len(c) for c in single_chunks) == len(expected_win)
    interp_chunks = list(it_interp_win)
    assert len(interp_chunks) == 2
    assert isinstance(expected_interp[0], PointColumns)
    assert sum(len(c) for c in interp_chunks if isinstance(c, PointColumns)) == len(
        expected_interp[0]
    )


def test_by_count_chunked_early_close_disposes_first_page_reader_and_parallel_dedups_errors() -> (
    None
):
    day = datetime(2026, 1, 1, tzinfo=UTC)
    end = day + timedelta(hours=3)
    p_a = FakePoint(
        "Plant.A",
        PIPointType.Float64,
        events=tuple(FakeEvent(day + timedelta(minutes=15 * i), float(i)) for i in range(12)),
    )
    p_b = FakePoint(
        "Plant.B",
        PIPointType.Float64,
        events=(FakeEvent(day + timedelta(hours=1), 10.0),),
    )
    p_err = FakePoint("Plant.Err", PIPointType.Float64, error="broken archive")
    register_server("PIDA01", (p_a, p_b, p_err), default=True)
    client = PIClient.connect("PIDA01")

    # iter_recorded_values_by_count_columns（chunk_max_count 指定）の途中 close() で
    # first_pages の CSR リーダーが即座に Dispose() される
    readers: list[_FakeBatchReader] = []

    def batch_opener(stream: object, max_tags: int, max_events: int) -> BatchReaderProtocol:
        del max_tags, max_events
        reader = _FakeBatchReader(stream, max_tags=1, max_events=5)  # type: ignore[arg-type]
        readers.append(reader)
        return reader

    set_batch_stream_opener(batch_opener)
    it_count = client.iter_recorded_values_by_count_columns(
        ["Plant.A", "Plant.B", "Plant.Err"], day, 10, chunk_max_count=4
    )
    first = next(it_count)
    assert isinstance(first, PointColumns)
    assert len(readers) == 1 and readers[0].disposed is False
    it_count.close()
    assert readers[0].disposed is True
    assert readers[0].dispose_calls == 1

    # 並列多窓（max_concurrency=3）でも壊れたタグの DATA_ERROR は 1 回だけ yield される
    fetcher = _FakeParallelFetcher(mode="buffer", batch_tags=1)
    set_parallel_fetcher(fetcher)
    items = list(
        client.iter_recorded_values_columns(
            ["Plant.Err", "Plant.A"],
            day,
            end,
            window=timedelta(hours=1),
            max_concurrency=3,
        )
    )
    data_errors = [
        item
        for item in items
        if isinstance(item, PointError) and item.kind is PointErrorKind.DATA_ERROR
    ]
    assert data_errors == [PointError("Plant.Err", PointErrorKind.DATA_ERROR, "broken archive")]
    assert all(r.dispose_calls == 1 for r in fetcher.readers)
