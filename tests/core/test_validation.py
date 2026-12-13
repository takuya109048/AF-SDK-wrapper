"""引数と AF のパスの検査（tests/fixtures/core/validation.json）。"""

import pytest
from fixture_data import load_fixture

from afsdk_wrapper.core import (
    InvalidArgumentError,
    check_monotonic_times,
    check_positive,
    parse_asset_path,
    parse_attribute_path,
    parse_element_path,
)

FIXTURE = load_fixture("validation")


@pytest.mark.parametrize(
    "case", FIXTURE["cases"], ids=[str(case["name"]) for case in FIXTURE["cases"]]
)
def test_paths_match_fixture(case: dict) -> None:
    path = case["input"]["path"]
    element, attribute = case["expected"]["element"], case["expected"]["attribute"]
    assert parse_asset_path(path) == (element, attribute)
    if attribute is None:
        assert parse_element_path(path) == element
        with pytest.raises(InvalidArgumentError):
            parse_attribute_path(path)
    else:
        assert parse_attribute_path(path) == (element, attribute)
        with pytest.raises(InvalidArgumentError):
            parse_element_path(path)


@pytest.mark.parametrize(
    "case", FIXTURE["error_cases"], ids=[str(case["name"]) for case in FIXTURE["error_cases"]]
)
def test_invalid_paths_match_fixture(case: dict) -> None:
    path = case["input"]["path"]
    for parse in (parse_asset_path, parse_element_path, parse_attribute_path):
        with pytest.raises(InvalidArgumentError):
            parse(path)


@pytest.mark.parametrize(
    "case",
    FIXTURE["positive_cases"],
    ids=[str(case["name"]) for case in FIXTURE["positive_cases"]],
)
def test_check_positive_matches_fixture(case: dict) -> None:
    name, value = case["input"]["name"], case["input"]["value"]
    if case["expected"]["valid"]:
        check_positive(name, value)
    else:
        with pytest.raises(InvalidArgumentError, match=case["expected"]["message"]):
            check_positive(name, value)


def _seconds(raw: float | str) -> float:
    return float(raw)  # "nan" / "inf" の文字列も float に変換できる


@pytest.mark.parametrize(
    "case",
    FIXTURE["monotonic_times_cases"],
    ids=[str(case["name"]) for case in FIXTURE["monotonic_times_cases"]],
)
def test_check_monotonic_times_matches_fixture(case: dict) -> None:
    seconds = [_seconds(raw) for raw in case["input"]["utc_seconds"]]
    if case["expected"]["valid"]:
        check_monotonic_times(seconds)
    else:
        with pytest.raises(InvalidArgumentError, match=case["expected"]["message"]):
            check_monotonic_times(seconds)


def test_check_monotonic_times_accepts_tuple_and_negative_zero() -> None:
    check_monotonic_times((0.0, -0.0, 1.0))
    with pytest.raises(TypeError):
        check_monotonic_times(["a"])  # type: ignore[list-item]


def test_check_positive_rejects_bool() -> None:
    with pytest.raises(TypeError):
        check_positive("count", True)
    with pytest.raises(TypeError):
        check_positive("count", False)
