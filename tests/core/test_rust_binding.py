"""PyO3 拡張モジュール `afsdk_wrapper._rust` 経由の Rust 連携テスト。"""

from pathlib import Path

import pytest

from afsdk_wrapper import _rust
from afsdk_wrapper.core import (
    AttributeInfo,
    BoundaryType,
    CalculationBasis,
    DigitalState,
    ElementInfo,
    InvalidArgumentError,
    PointError,
    PointErrorKind,
    PointInfo,
    PointType,
    Quality,
    RetrievalMode,
    StatusFlags,
    SummaryType,
    TimestampCalculation,
    quality_from_status,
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


RECORDS = (StatusFlags, DigitalState, PointInfo, ElementInfo, AttributeInfo, PointError)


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
