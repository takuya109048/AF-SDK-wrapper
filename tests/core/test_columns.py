"""列指向データ型 PointColumns と point_columns_from_parts の仕様テスト。"""

from __future__ import annotations

import array
import gc
import math
import struct

import pytest
from fixture_data import load_fixture

from afsdk_wrapper.core import (
    COLUMN_FLAG_ANNOTATED,
    COLUMN_FLAG_NUMERIC,
    COLUMN_FLAG_SUBSTITUTED,
    COLUMN_QUALITY_BAD,
    COLUMN_QUALITY_GOOD,
    COLUMN_QUALITY_QUESTIONABLE,
    DigitalState,
    InvalidArgumentError,
    PointColumns,
    PointError,
    PointErrorKind,
    order_results,
    point_columns_batch_from_buffers,
    point_columns_from_buffers,
    point_columns_from_parts,
)

FIXTURE = load_fixture("point_columns")
BATCH_FIXTURE = load_fixture("point_columns_batch")


def _special(value: object) -> float:
    return (
        {"nan": math.nan, "inf": math.inf, "-inf": -math.inf}[value]
        if isinstance(value, str)
        else float(value)
    )  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "case", FIXTURE["cases"], ids=[str(case["name"]) for case in FIXTURE["cases"]]
)
def test_point_columns_matches_fixture(case: dict) -> None:
    inp = case["input"]
    exp = case["expected"]
    cols = point_columns_from_parts(
        inp["point_name"],
        [_special(s) for s in inp["utc_seconds"]],
        [None if v is None else _special(v) for v in inp["values"]],
        inp["statuses"],
    )
    assert isinstance(cols, PointColumns)
    assert cols.point_name == inp["point_name"]
    assert len(cols) == len(exp["timestamps_us"])
    assert cols.timestamps_us.tolist() == exp["timestamps_us"]
    assert cols.qualities.tolist() == exp["qualities"]
    assert cols.flags.tolist() == exp["flags"]
    actual_vals = cols.values.tolist()
    expected_vals = [_special(v) for v in exp["values"]]
    assert len(actual_vals) == len(expected_vals)
    for actual, expected in zip(actual_vals, expected_vals, strict=True):
        if math.isnan(expected):
            assert math.isnan(actual)
        else:
            assert actual == expected


@pytest.mark.parametrize(
    "case", FIXTURE["error_cases"], ids=[str(case["name"]) for case in FIXTURE["error_cases"]]
)
def test_point_columns_errors_match_fixture(case: dict) -> None:
    inp = case["input"]
    with pytest.raises(InvalidArgumentError):
        point_columns_from_parts(
            inp["point_name"],
            [_special(s) for s in inp["utc_seconds"]],
            [None if v is None else _special(v) for v in inp["values"]],
            inp["statuses"],
        )


def test_memoryview_protocol_properties_and_lifetime_safety() -> None:
    cols = point_columns_from_parts(
        "Plant.Flow",
        [0.0, 1.0, 2.0],
        [10.5, 20, True],
        [192, 64 | 24, 0 | 32768],
    )
    ts_mv = cols.timestamps_us
    val_mv = cols.values
    q_mv = cols.qualities
    f_mv = cols.flags

    assert (ts_mv.format, ts_mv.itemsize, ts_mv.ndim, ts_mv.readonly) == ("q", 8, 1, True)
    assert (val_mv.format, val_mv.itemsize, val_mv.ndim, val_mv.readonly) == ("d", 8, 1, True)
    assert (q_mv.format, q_mv.itemsize, q_mv.ndim, q_mv.readonly) == ("B", 1, 1, True)
    assert (f_mv.format, f_mv.itemsize, f_mv.ndim, f_mv.readonly) == ("B", 1, 1, True)
    assert ts_mv.c_contiguous and val_mv.c_contiguous and q_mv.c_contiguous and f_mv.c_contiguous

    # 読み取り専用のため書き込みは TypeError
    with pytest.raises(TypeError):
        val_mv[0] = 99.0  # type: ignore[index]

    # 1 つの memoryview を release しても再取得できる
    val_mv.release()
    val_mv2 = cols.values
    assert val_mv2.tolist() == [10.5, 20.0, 1.0]
    assert q_mv.tolist() == [
        COLUMN_QUALITY_GOOD,
        COLUMN_QUALITY_QUESTIONABLE,
        COLUMN_QUALITY_BAD,
    ]
    assert f_mv.tolist() == [
        COLUMN_FLAG_NUMERIC,
        COLUMN_FLAG_NUMERIC | COLUMN_FLAG_SUBSTITUTED,
        COLUMN_FLAG_NUMERIC | COLUMN_FLAG_ANNOTATED,
    ]

    # PointColumns 本体を先に解放しても memoryview は安全に生存する
    del cols
    gc.collect()
    assert ts_mv.tolist() == [0, 1_000_000, 2_000_000]
    assert val_mv2.tolist() == [10.5, 20.0, 1.0]


def test_point_columns_buffer_protocol_respects_pybuf_nd_and_unhashable() -> None:
    import ctypes

    class _PyBuffer(ctypes.Structure):
        _fields_ = [
            ("buf", ctypes.c_void_p),
            ("obj", ctypes.c_void_p),
            ("len", ctypes.c_ssize_t),
            ("itemsize", ctypes.c_ssize_t),
            ("readonly", ctypes.c_int),
            ("ndim", ctypes.c_int),
            ("format", ctypes.c_char_p),
            ("shape", ctypes.POINTER(ctypes.c_ssize_t)),
            ("strides", ctypes.POINTER(ctypes.c_ssize_t)),
            ("suboffsets", ctypes.POINTER(ctypes.c_ssize_t)),
            ("internal", ctypes.c_void_p),
        ]

    get_buffer = ctypes.pythonapi.PyObject_GetBuffer
    get_buffer.argtypes = [ctypes.py_object, ctypes.POINTER(_PyBuffer), ctypes.c_int]
    get_buffer.restype = ctypes.c_int
    release_buffer = ctypes.pythonapi.PyBuffer_Release
    release_buffer.argtypes = [ctypes.POINTER(_PyBuffer)]
    release_buffer.restype = None

    pybuf_nd = 0x0008
    pybuf_strides = 0x0018

    cols = point_columns_from_parts("Plant.Flow", [0.0, 1.0], [10.0, 20.0], [192, 192])
    assert PointColumns.__hash__ is None
    with pytest.raises(TypeError):
        hash(cols)

    mv = cols.timestamps_us
    buf = _PyBuffer()
    assert get_buffer(mv.obj, ctypes.byref(buf), pybuf_nd) == 0
    try:
        assert bool(buf.shape) is True
        assert bool(buf.strides) is False
    finally:
        release_buffer(ctypes.byref(buf))

    buf_strides = _PyBuffer()
    assert get_buffer(mv.obj, ctypes.byref(buf_strides), pybuf_strides) == 0
    try:
        assert bool(buf_strides.shape) is True
        assert bool(buf_strides.strides) is True
        assert buf_strides.strides[0] == 8
    finally:
        release_buffer(ctypes.byref(buf_strides))
    mv.release()


def test_empty_and_non_list_and_non_numeric_inputs() -> None:
    empty = point_columns_from_parts("Plant.Empty", (), (), ())
    assert len(empty) == 0
    assert empty.timestamps_us.tolist() == []
    assert empty.values.tolist() == []
    assert empty.qualities.tolist() == []
    assert empty.flags.tolist() == []
    assert repr(empty) == "PointColumns(point_name='Plant.Empty', count=0)"

    cols = point_columns_from_parts(
        "Plant.Mixed",
        (0.0, 1.0, 2.0, 3.0),
        (False, "text", DigitalState("No Data", 248), None),
        (192, 192, 0, 0),
    )
    assert cols.values[0] == 0.0
    assert math.isnan(cols.values[1])
    assert math.isnan(cols.values[2])
    assert math.isnan(cols.values[3])
    assert cols.flags.tolist() == [COLUMN_FLAG_NUMERIC, 0, 0, 0]

    with pytest.raises(TypeError):
        point_columns_from_parts("A", [0.0], [[1.0]], [192])  # type: ignore[list-item]


class _ShrinkingStatus:
    """整数への変換（__index__）で値の列を空にする状態（変換中の列の変更を再現する）。"""

    def __init__(self, target: list[object]) -> None:
        self._target = target

    def __index__(self) -> int:
        self._target.clear()
        return 192


def test_point_columns_from_parts_rejects_lists_changed_during_conversion() -> None:
    values: list[object] = [1.0, 2.0, 3.0]
    statuses: list[object] = [_ShrinkingStatus(values), 192, 192]
    with pytest.raises(InvalidArgumentError, match="changed during conversion"):
        point_columns_from_parts("A", [0.0, 1.0, 2.0], values, statuses)  # type: ignore[arg-type]


def test_equality_and_order_results_with_point_columns() -> None:
    a = point_columns_from_parts("A", [0.0, 1.0], [1.5, None], [192, 0])
    b = point_columns_from_parts("A", [0.0, 1.0], [1.5, DigitalState("No Data", 248)], [192, 0])
    c = point_columns_from_parts("A", [0.0, 1.0], [math.nan, None], [192, 0])
    assert a == b
    assert c != c  # 数値 NaN は IEEE 754 に従い不一致
    assert a != point_columns_from_parts("B", [0.0, 1.0], [1.5, None], [192, 0])

    other = point_columns_from_parts("b", [2.0], [3.0], [192])
    ordered = order_results(["B", "Missing", "a", "B"], [a, other])
    assert ordered[0] is other
    assert ordered[1] == PointError(
        "Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing"
    )
    assert ordered[2] is a
    assert ordered[3] is other


def test_point_columns_from_buffers_roundtrip_and_types() -> None:
    original = point_columns_from_parts(
        "Plant.Flow",
        [0.0, 1.5, 2.0],
        [10.5, None, -3.25],
        [192, 0, 64 | 24 | 32768],
    )
    # memoryview から直接再構築（ゼロコピー借用）
    from_mv = point_columns_from_buffers(
        "Plant.Flow",
        original.timestamps_us,
        original.values,
        original.qualities,
        original.flags,
    )
    assert from_mv == original

    # bytes / bytearray / array.array からも構築できる
    from_bytes = point_columns_from_buffers(
        "Plant.Flow",
        original.timestamps_us.tobytes(),
        bytearray(original.values.tobytes()),
        bytes(original.qualities),
        array.array("B", original.flags),
    )
    assert from_bytes == original

    # 非数値（FLAG_NUMERIC == 0）に 0.0 が入っていても NaN に正規化される
    normalized = point_columns_from_buffers(
        "Plant.Norm",
        struct.pack("<q", 0),
        struct.pack("<d", 123.0),
        bytes([COLUMN_QUALITY_BAD]),
        bytes([0]),
    )
    assert math.isnan(normalized.values[0])

    # 空バッファ
    empty = point_columns_from_buffers("Plant.Empty", b"", b"", b"", b"")
    assert len(empty) == 0


@pytest.mark.parametrize(
    "case",
    FIXTURE["buffer_error_cases"],
    ids=[str(case["name"]) for case in FIXTURE["buffer_error_cases"]],
)
def test_point_columns_from_buffers_errors_match_fixture(case: dict) -> None:
    inp = case["input"]
    ts_bytes = b"".join(struct.pack("<q", t) for t in inp["timestamps_us"])
    val_bytes = b"".join(struct.pack("<d", _special(v)) for v in inp["values"])
    q_bytes = bytes(inp["qualities"])
    f_bytes = bytes(inp["flags"])
    with pytest.raises(InvalidArgumentError):
        point_columns_from_buffers("Plant.Flow", ts_bytes, val_bytes, q_bytes, f_bytes)


def test_point_columns_from_buffers_rejects_bad_buffers() -> None:
    # 8 の倍数でないバイト長
    with pytest.raises(InvalidArgumentError, match="multiple of 8"):
        point_columns_from_buffers("A", b"\x00\x01\x02", b"", b"", b"")
    with pytest.raises(InvalidArgumentError, match="multiple of 8"):
        point_columns_from_buffers("A", b"", b"\x00\x01\x02", b"", b"")

    # 非連続スライス（ストライドあり）は BufferError
    cols = point_columns_from_parts("A", [0.0, 1.0, 2.0, 3.0], [1.0, 2.0, 3.0, 4.0], [192] * 4)
    with pytest.raises(BufferError):
        point_columns_from_buffers(
            "A",
            cols.timestamps_us[::2],
            cols.values[::2],
            cols.qualities[::2],
            cols.flags[::2],
        )

    # Buffer Protocol 非対応型は TypeError
    with pytest.raises(TypeError):
        point_columns_from_buffers("A", "not-bytes", b"", b"", b"")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "case",
    BATCH_FIXTURE["cases"],
    ids=[str(case["name"]) for case in BATCH_FIXTURE["cases"]],
)
def test_point_columns_batch_from_buffers_matches_fixture(case: dict) -> None:
    inp = case["input"]
    offsets = b"".join(struct.pack("<q", o) for o in inp["offsets"])
    ts = b"".join(struct.pack("<q", t) for t in inp["timestamps_us"])
    vals = b"".join(struct.pack("<d", _special(v)) for v in inp["values"])
    qs = bytes(inp["qualities"])
    fs = bytes(inp["flags"])

    actual = point_columns_batch_from_buffers(inp["point_names"], offsets, ts, vals, qs, fs)
    assert isinstance(actual, tuple)
    assert len(actual) == len(case["expected"])
    for col, exp in zip(actual, case["expected"], strict=True):
        assert isinstance(col, PointColumns)
        assert col.point_name == exp["point_name"]
        assert col.timestamps_us.tolist() == exp["timestamps_us"]
        assert col.qualities.tolist() == exp["qualities"]
        assert col.flags.tolist() == exp["flags"]
        actual_vals = col.values.tolist()
        expected_vals = [_special(v) for v in exp["values"]]
        assert len(actual_vals) == len(expected_vals)
        for a, e in zip(actual_vals, expected_vals, strict=True):
            if math.isnan(e):
                assert math.isnan(a)
            else:
                assert a == e


@pytest.mark.parametrize(
    "case",
    BATCH_FIXTURE["error_cases"],
    ids=[str(case["name"]) for case in BATCH_FIXTURE["error_cases"]],
)
def test_point_columns_batch_from_buffers_errors_match_fixture(case: dict) -> None:
    inp = case["input"]
    offsets = b"".join(struct.pack("<q", o) for o in inp["offsets"])
    ts = b"".join(struct.pack("<q", t) for t in inp["timestamps_us"])
    vals = b"".join(struct.pack("<d", _special(v)) for v in inp["values"])
    qs = bytes(inp["qualities"])
    fs = bytes(inp["flags"])
    with pytest.raises(InvalidArgumentError):
        point_columns_batch_from_buffers(inp["point_names"], offsets, ts, vals, qs, fs)


def test_point_columns_batch_from_buffers_types_and_bad_inputs() -> None:
    # array.array / bytearray / memoryview など各種 Buffer Protocol とタプル point_names に対応
    offsets_arr = array.array("q", [0, 2, 2, 3])
    ts_arr = array.array("q", [0, 1_000_000, 2_000_000])
    val_arr = array.array("d", [1.5, 2.5, 3.5])
    q_buf = bytearray([COLUMN_QUALITY_GOOD, COLUMN_QUALITY_GOOD, COLUMN_QUALITY_BAD])
    f_buf = memoryview(bytes([COLUMN_FLAG_NUMERIC, COLUMN_FLAG_NUMERIC, COLUMN_FLAG_NUMERIC]))

    batch = point_columns_batch_from_buffers(
        ("A", "Empty", "B"), offsets_arr, ts_arr, val_arr, q_buf, f_buf
    )
    assert len(batch) == 3
    assert batch[0] == point_columns_from_parts("A", [0.0, 1.0], [1.5, 2.5], [192, 192])
    assert batch[1] == point_columns_from_parts("Empty", [], [], [])
    assert batch[2] == point_columns_from_parts("B", [2.0], [3.5], [0])

    # bare str / bytes の point_names は 1 文字ずつ分解せず TypeError
    zero = struct.pack("<q", 0)
    with pytest.raises(TypeError, match="point_names"):
        point_columns_batch_from_buffers("A", struct.pack("<qq", 0, 0), b"", b"", b"", b"")
    with pytest.raises(TypeError, match="point_names"):
        point_columns_batch_from_buffers(b"A", struct.pack("<qq", 0, 0), b"", b"", b"", b"")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="point_names"):
        point_columns_batch_from_buffers([123], struct.pack("<qq", 0, 0), b"", b"", b"", b"")  # type: ignore[list-item]

    # 8 の倍数でないバイト長
    with pytest.raises(InvalidArgumentError, match="multiple of 8"):
        point_columns_batch_from_buffers(["A"], b"\x00\x01\x02", b"", b"", b"", b"")
    with pytest.raises(InvalidArgumentError, match="multiple of 8"):
        point_columns_batch_from_buffers([], zero, b"\x00\x01\x02", b"", b"", b"")
    with pytest.raises(InvalidArgumentError, match="multiple of 8"):
        point_columns_batch_from_buffers([], zero, b"", b"\x00\x01\x02", b"", b"")

    # 非連続スライス（BufferError）・非バッファ（TypeError）
    with pytest.raises(BufferError):
        point_columns_batch_from_buffers(["A"], memoryview(b"\x00" * 32)[::2], b"", b"", b"", b"")
    with pytest.raises(TypeError):
        point_columns_batch_from_buffers([], "bad", b"", b"", b"", b"")  # type: ignore[arg-type]
