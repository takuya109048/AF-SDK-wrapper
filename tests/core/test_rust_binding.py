"""PyO3 拡張モジュール `afsdk_wrapper._rust` 経由の Rust 連携テスト。"""

import math
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path

import pytest

from afsdk_wrapper import _rust
from afsdk_wrapper.core import (
    AttributeInfo,
    AttributeValue,
    BoundaryType,
    CalculationBasis,
    ChunkCursorStep,
    CursorBoundary,
    DigitalState,
    ElementInfo,
    InvalidArgumentError,
    PageType,
    PIValue,
    PointError,
    PointErrorKind,
    PointInfo,
    PointSummaries,
    PointType,
    PointValue,
    PointValues,
    Quality,
    RetrievalMode,
    StatusFlags,
    SummaryType,
    TimestampCalculation,
    interval_seconds,
    pi_value_from_parts,
    pi_values_from_parts,
    point_values_from_parts,
    quality_from_status,
    utc_seconds,
)


def test_rust_extension_module_is_compiled_binary() -> None:
    module_file = _rust.__file__
    assert module_file is not None
    assert Path(module_file).suffix in {".so", ".pyd", ".dylib"}


def test_rust_quality_from_status_direct_and_error_translation() -> None:
    assert _rust.quality_from_status(192) == StatusFlags(Quality.GOOD, False, False)
    with pytest.raises(ValueError, match="negative"):
        _rust.quality_from_status(-1)
    assert quality_from_status(192) == StatusFlags(Quality.GOOD, False, False)
    with pytest.raises(InvalidArgumentError):
        quality_from_status(-(1 << 80))
    with pytest.raises(InvalidArgumentError):
        quality_from_status(1 << 80)


def test_rust_order_result_indices_direct() -> None:
    assert _rust.order_result_indices(["b", "Missing", "A"], ["a", "B"]) == [
        1,
        PointError("Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing"),
        0,
    ]


ENUMS = (
    Quality,
    PointType,
    SummaryType,
    PointErrorKind,
    CalculationBasis,
    TimestampCalculation,
    BoundaryType,
    RetrievalMode,
    PageType,
)


@pytest.mark.parametrize("enum", ENUMS)
def test_enums_are_rust_classes(enum: type) -> None:
    assert enum.__module__ == "afsdk_wrapper.core"
    assert _rust.__dict__[enum.__name__] is enum


def test_enum_members_behave_like_python_enum() -> None:
    member = SummaryType.STD_DEV
    assert (member.name, member.value) == ("STD_DEV", "std_dev")
    assert repr(member) == "<SummaryType.STD_DEV: 'std_dev'>"
    assert str(member) == "SummaryType.STD_DEV"
    assert SummaryType("std_dev") == member
    assert hash(SummaryType("std_dev")) == hash(member)
    assert {member: 1}[SummaryType("std_dev")] == 1
    assert member != SummaryType.TOTAL
    assert member != "std_dev"
    with pytest.raises(AttributeError):
        member.name = "x"  # type: ignore[misc]


def test_enum_members_returned_from_rust_are_identical() -> None:
    assert quality_from_status(0).quality is Quality.BAD
    assert quality_from_status(64).quality is Quality.QUESTIONABLE


@pytest.mark.parametrize("value", ["", "GOOD", "Good", "unknown"])
def test_enum_rejects_unknown_values(value: str) -> None:
    with pytest.raises(ValueError, match="is not a valid Quality"):
        Quality(value)


RECORDS = (
    StatusFlags,
    DigitalState,
    PointInfo,
    ElementInfo,
    AttributeInfo,
    PointError,
    CursorBoundary,
    ChunkCursorStep,
)


@pytest.mark.parametrize("record", RECORDS)
def test_records_are_rust_classes(record: type) -> None:
    assert record.__module__ == "afsdk_wrapper.core"
    assert _rust.__dict__[record.__name__] is record


def test_records_behave_like_frozen_dataclasses() -> None:
    state = DigitalState("I/O Timeout", 246)
    assert state == DigitalState(name="I/O Timeout", code=246)
    assert hash(state) == hash(DigitalState("I/O Timeout", 246))
    assert state != DigitalState("I/O Timeout", 247)
    assert state != ("I/O Timeout", 246)
    assert (state.name, state.code) == ("I/O Timeout", 246)
    assert repr(state) == "DigitalState(name='I/O Timeout', code=246)"
    with pytest.raises(AttributeError):
        state.code = 1  # type: ignore[misc]
    match state:
        case DigitalState(name, code):
            assert (name, code) == ("I/O Timeout", 246)


def test_record_reprs_match_dataclasses() -> None:
    assert repr(StatusFlags(Quality.BAD, True, False)) == (
        "StatusFlags(quality=<Quality.BAD: 'bad'>, substituted=True, annotated=False)"
    )
    assert repr(PointInfo("A'B", PointType.INT32, False)) == (
        "PointInfo(name=\"A'B\", point_type=<PointType.INT32: 'int32'>, step=False)"
    )
    assert repr(AttributeInfo("Flow", "\\\\S\\D\\E|Flow", "", False, None)) == (
        "AttributeInfo(name='Flow', path='\\\\\\\\S\\\\D\\\\E|Flow', description='', "
        "has_children=False, pi_point=None)"
    )
    assert repr(PointError("A", PointErrorKind.DATA_ERROR, "boom")) == (
        "PointError(point_name='A', kind=<PointErrorKind.DATA_ERROR: 'data_error'>, message='boom')"
    )


def test_records_reject_wrong_field_types() -> None:
    with pytest.raises(TypeError):
        DigitalState(246, "I/O Timeout")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        PointInfo("A", "int32", False)  # type: ignore[arg-type]


VALUE_TYPES = (PIValue, PointValue, PointValues, PointSummaries, AttributeValue)
T0 = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("value_type", VALUE_TYPES)
def test_value_types_are_rust_classes(value_type: type) -> None:
    assert value_type.__module__ == "afsdk_wrapper.core"
    assert _rust.__dict__[value_type.__name__] is value_type


def test_pi_value_behaves_like_frozen_dataclass() -> None:
    value = PIValue(T0, 1.5)
    assert (value.timestamp, value.value, value.quality) == (T0, 1.5, Quality.GOOD)
    assert (value.substituted, value.annotated) == (False, False)
    assert value == PIValue(timestamp=T0, value=1.5, quality=Quality.GOOD)
    assert value != PIValue(T0, 1.5, Quality.BAD)
    assert value != PIValue(T0 + timedelta(microseconds=1), 1.5)
    assert value != (T0, 1.5)
    assert repr(value) == (
        "PIValue(timestamp=datetime.datetime(2026, 1, 1, 0, 0, tzinfo=datetime.timezone.utc), "
        "value=1.5, quality=<Quality.GOOD: 'good'>, substituted=False, annotated=False)"
    )
    with pytest.raises(AttributeError):
        value.value = 2.0  # type: ignore[misc]
    match value:
        case PIValue(timestamp, number):
            assert (timestamp, number) == (T0, 1.5)


def test_pi_value_equality_follows_python_rules() -> None:
    # dataclass と同じく、フィールドを Python の == で比べる（1 == 1.0 == True）
    assert PIValue(T0, 1) == PIValue(T0, 1.0) == PIValue(T0, True)
    assert PIValue(T0, 0) == PIValue(T0, -0.0) == PIValue(T0, False)
    assert hash(PIValue(T0, 1)) == hash(PIValue(T0, 1.0))
    assert PIValue(T0, "1") != PIValue(T0, 1)
    # 53bit を超える整数と float の境界でも Python の int == float と一致する
    assert PIValue(T0, 1 << 53) == PIValue(T0, float(1 << 53))
    assert PIValue(T0, (1 << 53) + 1) != PIValue(T0, float(1 << 53))
    assert PIValue(T0, -(1 << 63)) == PIValue(T0, float(-(1 << 63)))
    assert PIValue(T0, (1 << 63) - 1) != PIValue(T0, float(1 << 63))
    assert PIValue(T0, math.nan) != PIValue(T0, math.nan)
    assert PIValue(T0, math.inf) == PIValue(T0, math.inf)
    assert PIValue(T0, 0) != PIValue(T0, math.inf)
    assert PIValue(T0, 1, substituted=True) != PIValue(T0, 1, substituted=False)
    assert PIValue(T0, 1, annotated=True) != PIValue(T0, 1, annotated=False)
    # from_parts で作った遅延 timestamp の比較でも一致する
    s0 = utc_seconds(T0)
    assert pi_value_from_parts(s0, 1.0, 192) == pi_value_from_parts(s0, 1, 192)
    assert pi_value_from_parts(s0, 1.0, 192) != pi_value_from_parts(s0, 2.0, 192)
    state = DigitalState("No Data", 248)
    assert PIValue(T0, state, Quality.BAD) == PIValue(T0, DigitalState("No Data", 248), Quality.BAD)


def test_datetime_and_timedelta_subclasses_are_accepted() -> None:
    class SubDateTime(datetime):
        pass

    class SubTimeDelta(timedelta):
        pass

    dt = SubDateTime(2026, 1, 1, tzinfo=UTC)
    td = SubTimeDelta(seconds=10)
    assert PIValue(dt, 1.0).timestamp == T0
    assert utc_seconds(dt) == utc_seconds(T0)
    assert interval_seconds(td) == 10.0


def test_pi_value_keeps_value_types() -> None:
    for raw in (True, 3, 2.5, "text", DigitalState("Running", 1)):
        assert type(PIValue(T0, raw).value) is type(raw)
    with pytest.raises(TypeError):
        PIValue(T0, None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        PIValue(T0, [1])  # type: ignore[arg-type]


def test_pi_value_timestamp_is_normalized_to_utc() -> None:
    zero_offset = datetime(2026, 1, 1, tzinfo=timezone(timedelta(0)))
    value = PIValue(zero_offset, 1)
    assert value.timestamp == T0
    assert value.timestamp.tzinfo is UTC
    before_epoch = datetime(1960, 1, 1, 12, 30, 15, 123456, tzinfo=UTC)
    assert PIValue(before_epoch, 1).timestamp == before_epoch
    with pytest.raises(TypeError):
        PIValue("2026-01-01T00:00:00Z", 1)  # type: ignore[arg-type]
    with pytest.raises(InvalidArgumentError):
        PIValue(datetime(2026, 1, 1), 1)


def test_containers_keep_their_contents() -> None:
    first, second = PIValue(T0, 1.0), PIValue(T0 + timedelta(hours=1), 2.0)
    values = PointValues("A", [first, second])
    assert values.values == (first, second)
    assert values.values[0] is first
    assert values == PointValues(point_name="A", values=(first, second))
    assert hash(values) == hash(PointValues("A", (first, second)))
    assert repr(PointValue("A", first)) == f"PointValue(point_name='A', value={first!r})"
    with pytest.raises(TypeError):
        PointValues("A", (1.0,))  # type: ignore[arg-type]
    summaries = {SummaryType.TOTAL: (first,)}
    result = PointSummaries("A", summaries)
    assert result.summaries == summaries
    assert result.summaries[SummaryType.TOTAL] is summaries[SummaryType.TOTAL]
    summaries[SummaryType.AVERAGE] = (second,)
    assert list(result.summaries) == [SummaryType.TOTAL]
    with pytest.raises(TypeError):
        result.summaries[SummaryType.COUNT] = (first,)  # type: ignore[index]
    assert PointSummaries.__hash__ is None
    with pytest.raises(TypeError):
        hash(result)
    assert PointSummaries("A", result.summaries) == result
    for bad in (123, [1, 2], "not-a-mapping"):
        with pytest.raises(TypeError):
            PointSummaries("A", bad)  # type: ignore[arg-type]
    assert result == PointSummaries("A", {SummaryType.TOTAL: (first,)})
    with pytest.raises(TypeError):
        PointSummaries("A", {"total": (first,)})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        PointSummaries("A", {SummaryType.TOTAL: [first]})  # type: ignore[dict-item]
    assert AttributeValue("\\\\S\\D\\E|A", None).value is None
    assert AttributeValue("p", first) == AttributeValue("p", PIValue(T0, 1.0))


def test_pi_value_nan_hash_is_stable_across_allocations() -> None:
    nan_val = PIValue(T0, math.nan)
    h1 = hash(nan_val)
    # 別の float を多数確保して一時 PyFloat のアドレス再利用を崩す
    _noise = [float(i) + 0.123 for i in range(1000)]
    h2 = hash(nan_val)
    assert h1 == h2
    assert nan_val in {nan_val}
    pv = PointValue("A", nan_val)
    pvs = PointValues("A", (nan_val,))
    av = AttributeValue("\\\\S\\D\\E|A", nan_val)
    assert pv in {pv}
    assert pvs in {pvs}
    assert av in {av}
    del _noise


class _MutatingStatus:
    def __init__(self, target: list[object], action: str) -> None:
        self._target = target
        self._action = action

    def __index__(self) -> int:
        if self._action == "shrink":
            self._target.clear()
        else:
            self._target.append(99.0)
        return 192


@pytest.mark.parametrize("action", ["shrink", "grow"])
def test_pi_values_and_point_values_from_parts_reject_mutated_lists(action: str) -> None:
    values: list[object] = [1.0, 2.0, 3.0]
    statuses: list[object] = [_MutatingStatus(values, action), 192, 192]
    with pytest.raises(InvalidArgumentError, match="changed during conversion"):
        pi_values_from_parts([0.0, 1.0, 2.0], values, statuses)  # type: ignore[arg-type]

    values2: list[object] = [1.0, 2.0, 3.0]
    statuses2: list[object] = [_MutatingStatus(values2, action), 192, 192]
    with pytest.raises(InvalidArgumentError, match="changed during conversion"):
        point_values_from_parts("A", [0.0, 1.0, 2.0], values2, statuses2)  # type: ignore[arg-type]


class _NaiveTzInfo(tzinfo):
    """utcoffset() が None を返す tzinfo（Python 仕様上 naive）。"""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return None

    def dst(self, dt: datetime | None) -> timedelta | None:
        return None

    def tzname(self, dt: datetime | None) -> str | None:
        return None


def test_naive_tzinfo_and_timedelta_extremes() -> None:
    naive_with_tz = datetime(2026, 1, 1, tzinfo=_NaiveTzInfo())
    with pytest.raises(InvalidArgumentError):
        utc_seconds(naive_with_tz)
    with pytest.raises(InvalidArgumentError):
        PIValue(naive_with_tz, 1.0)
    assert interval_seconds(timedelta.max) == timedelta.max.total_seconds()
    assert interval_seconds(timedelta.min) == timedelta.min.total_seconds()
