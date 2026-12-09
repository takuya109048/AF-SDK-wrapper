"""core の列挙型と AF SDK の列挙型の値の対応（tests/fixtures/core/af_enum_values.json）。"""

from collections.abc import Callable

import pytest
from fixture_data import load_fixture

from afsdk_wrapper.core import (
    BoundaryType,
    CalculationBasis,
    InvalidArgumentError,
    PointType,
    RetrievalMode,
    SummaryType,
    TimestampCalculation,
    boundary_type_af_value,
    calculation_basis_af_value,
    point_type_from_af_value,
    retrieval_mode_af_value,
    summary_type_from_af_value,
    summary_types_af_value,
    timestamp_calculation_af_value,
)

FIXTURE = load_fixture("af_enum_values")


def _to_af(enum: str, member: str) -> int:
    """core のメンバーを AF SDK の値にする（PIPointType は AF SDK から読むだけのため対象外）。"""
    converters: dict[str, Callable[[str], int]] = {
        "summary_type": lambda value: summary_types_af_value([SummaryType(value)]),
        "calculation_basis": lambda value: calculation_basis_af_value(CalculationBasis(value)),
        "timestamp_calculation": lambda value: timestamp_calculation_af_value(
            TimestampCalculation(value)
        ),
        "boundary_type": lambda value: boundary_type_af_value(BoundaryType(value)),
        "retrieval_mode": lambda value: retrieval_mode_af_value(RetrievalMode(value)),
    }
    return converters[enum](member)


@pytest.mark.parametrize(
    "case", FIXTURE["cases"], ids=[str(case["name"]) for case in FIXTURE["cases"]]
)
def test_af_values_match_fixture(case: dict) -> None:
    enum, member = case["input"]["enum"], case["input"]["member"]
    value = case["expected"]["value"]
    if enum == "point_type":
        assert point_type_from_af_value(value) == PointType(member)
        return
    assert _to_af(enum, member) == value
    if enum == "summary_type":
        assert summary_type_from_af_value(value) == SummaryType(member)


@pytest.mark.parametrize(
    "case",
    FIXTURE["summary_types_cases"],
    ids=[str(case["name"]) for case in FIXTURE["summary_types_cases"]],
)
def test_summary_types_af_value_matches_fixture(case: dict) -> None:
    members = [SummaryType(member) for member in case["input"]["members"]]
    assert summary_types_af_value(members) == case["expected"]["value"]
    assert summary_types_af_value(frozenset(members)) == case["expected"]["value"]


@pytest.mark.parametrize(
    "case", FIXTURE["error_cases"], ids=[str(case["name"]) for case in FIXTURE["error_cases"]]
)
def test_errors_match_fixture(case: dict) -> None:
    data = case["input"]
    with pytest.raises(InvalidArgumentError):
        match data["function"]:
            case "point_type_from_af_value":
                point_type_from_af_value(data["value"])
            case "summary_type_from_af_value":
                summary_type_from_af_value(data["value"])
            case "summary_types_af_value":
                summary_types_af_value([SummaryType(member) for member in data["members"]])
            case other:
                raise AssertionError(f"unexpected function: {other}")


def test_summary_types_accept_any_iterable() -> None:
    assert summary_types_af_value(iter([SummaryType.TOTAL, SummaryType.COUNT])) == 129


def test_summary_types_reject_other_types() -> None:
    with pytest.raises(TypeError):
        summary_types_af_value(["total"])  # type: ignore[list-item]


def test_converted_members_are_class_members() -> None:
    assert point_type_from_af_value(101) is PointType.DIGITAL
    assert summary_type_from_af_value(8192) is SummaryType.PERCENT_GOOD
