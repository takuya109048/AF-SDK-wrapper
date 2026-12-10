"""core の列挙型と AF SDK の列挙型の値の対応（tests/fixtures/core/af_enum_values.json）。"""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fixture_data import load_fixture

from afsdk_wrapper.core import (
    BoundaryType,
    CalculationBasis,
    InvalidArgumentError,
    PageType,
    PIValue,
    PointType,
    RetrievalMode,
    SummaryType,
    TimestampCalculation,
    boundary_type_af_value,
    calculation_basis_af_value,
    page_type_af_value,
    point_summaries_from_parts,
    point_type_from_af_value,
    retrieval_mode_af_value,
    summary_type_from_af_value,
    summary_types_af_value,
    timestamp_calculation_af_value,
)

FIXTURE = load_fixture("af_enum_values")
TIME = datetime(2026, 1, 1, tzinfo=UTC)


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
        "page_type": lambda value: page_type_af_value(PageType(value)),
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
            case "summary_types_from_af_values":
                point_summaries_from_parts("Plant.Flow", data["values"], [()] * len(data["values"]))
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


@pytest.mark.parametrize(
    "case",
    FIXTURE["summary_result_keys_cases"],
    ids=[str(case["name"]) for case in FIXTURE["summary_result_keys_cases"]],
)
def test_point_summaries_keys_match_fixture(case: dict) -> None:
    values = case["input"]["values"]
    groups = [(PIValue(TIME, float(index)),) for index in range(len(values))]
    summaries = point_summaries_from_parts("Plant.Flow", values, groups)
    assert summaries.point_name == "Plant.Flow"
    assert list(summaries.summaries) == [
        SummaryType(member) for member in case["expected"]["members"]
    ]
    assert list(summaries.summaries.values()) == groups


def test_point_summaries_lengths_must_match() -> None:
    with pytest.raises(InvalidArgumentError):
        point_summaries_from_parts("Plant.Flow", [1, 2], [()])


def test_point_summaries_values_must_be_pi_value_tuples() -> None:
    with pytest.raises(TypeError):
        point_summaries_from_parts("Plant.Flow", [1], [[1.0]])  # type: ignore[list-item]
