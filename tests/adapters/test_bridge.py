"""オプション C# ブリッジ DLL（adapters/bridge.py）の読み込み・フォールバック・列抽出テスト。"""

from __future__ import annotations

import math
import struct
import sys
from collections.abc import Buffer, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFValues, AFValueStatus
from OSIsoft.AF.PI import PIPointType
from System import ArgumentOutOfRangeException, Convert
from System import Exception as NetException

from afsdk_wrapper.adapters import convert, is_bridge_loaded, load_afsdk, load_bridge
from afsdk_wrapper.adapters.bridge import (
    BRIDGE_DLL_ENV,
    get_column_extractor,
    set_column_extractor,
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
