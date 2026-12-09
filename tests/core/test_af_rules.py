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
    af_code,
    check_element_path,
    check_positive,
    point_type_from_af_code,
    split_attribute_path,
    summary_type_from_af_flag,
    summary_types_af_flags,
)

PATHS = load_fixture("af_path")


@pytest.mark.parametrize("case", PATHS["cases"], ids=[str(c["name"]) for c in PATHS["cases"]])
def test_element_path_matches_fixture(case: dict) -> None:
    if case["expected"]["valid"]:
        check_element_path(case["input"]["path"])
    else:
        with pytest.raises(InvalidArgumentError):
            check_element_path(case["input"]["path"])


@pytest.mark.parametrize(
    "case", PATHS["attribute_cases"], ids=[str(c["name"]) for c in PATHS["attribute_cases"]]
)
def test_attribute_path_matches_fixture(case: dict) -> None:
    expected = case["expected"]["parts"]
    if expected is None:
        with pytest.raises(InvalidArgumentError):
            split_attribute_path(case["input"]["path"])
    else:
        assert split_attribute_path(case["input"]["path"]) == tuple(expected)


@pytest.mark.parametrize(
    ("code", "point_type"),
    [
        (0, PointType.NULL),
        (6, PointType.INT16),
        (13, PointType.FLOAT64),
        (101, PointType.DIGITAL),
        (102, PointType.BLOB),
        (104, PointType.TIMESTAMP),
        (105, PointType.STRING),
    ],
)
def test_point_type_from_af_code(code: int, point_type: PointType) -> None:
    assert point_type_from_af_code(code) is point_type


def test_unknown_point_type_code() -> None:
    with pytest.raises(InvalidArgumentError, match="PIPointType"):
        point_type_from_af_code(7)


def test_summary_type_flags() -> None:
    assert summary_types_af_flags({SummaryType.TOTAL, SummaryType.PERCENT_GOOD}) == 8193
    assert summary_types_af_flags([SummaryType.COUNT, SummaryType.COUNT]) == 128
    assert summary_type_from_af_flag(32) is SummaryType.STD_DEV
    with pytest.raises(InvalidArgumentError, match="must not be empty"):
        summary_types_af_flags([])
    with pytest.raises(InvalidArgumentError):
        summary_type_from_af_flag(3)
    with pytest.raises(TypeError):
        summary_types_af_flags(["total"])  # type: ignore[list-item]


def test_af_codes_match_reference() -> None:
    assert af_code(CalculationBasis.EVENT_WEIGHTED_INCLUDE_BOTH_ENDS) == 6
    assert af_code(TimestampCalculation.MOST_RECENT_TIME) == 2
    assert af_code(BoundaryType.OUTSIDE) == 1
    assert [af_code(mode) for mode in (RetrievalMode.EXACT, RetrievalMode.AFTER)] == [4, 7]
    with pytest.raises(TypeError):
        af_code(SummaryType.TOTAL)  # type: ignore[arg-type]


def test_check_positive() -> None:
    check_positive("count", 1)
    with pytest.raises(InvalidArgumentError, match="count must be positive"):
        check_positive("count", 0)
