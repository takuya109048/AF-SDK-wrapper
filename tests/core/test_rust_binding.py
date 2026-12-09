"""PyO3 拡張モジュール `afsdk_wrapper._rust` 経由の Rust 連携テスト。"""

from pathlib import Path

import pytest

from afsdk_wrapper import _rust
from afsdk_wrapper.core import (
    BoundaryType,
    CalculationBasis,
    InvalidArgumentError,
    PointErrorKind,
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
    quality, substituted, annotated = _rust.quality_from_status(192)
    assert quality is Quality.GOOD and (substituted, annotated) == (False, False)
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
        ("Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing"),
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
