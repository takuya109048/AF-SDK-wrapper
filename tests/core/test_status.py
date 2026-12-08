import pytest
from fixture_data import load_cases

from afsdk_wrapper.core import InvalidArgumentError, Quality, StatusFlags, quality_from_status

CASES = load_cases("quality_from_status")


@pytest.mark.parametrize("case", CASES, ids=[str(case["name"]) for case in CASES])
def test_fixture(case: dict) -> None:
    expected = case["expected"]
    assert quality_from_status(case["input"]["status"]) == StatusFlags(
        quality=Quality(expected["quality"]),
        substituted=expected["substituted"],
        annotated=expected["annotated"],
    )


def test_negative_status() -> None:
    with pytest.raises(InvalidArgumentError):
        quality_from_status(-1)
