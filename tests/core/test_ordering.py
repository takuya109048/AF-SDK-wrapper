import pytest
from fixture_data import load_cases

from afsdk_wrapper.core import PointError, PointErrorKind, PointValues, order_results

CASES = load_cases("order_results")


def build(entry: dict) -> PointValues | PointError:
    if entry["result"] == "values":
        return PointValues(entry["point_name"], ())
    return PointError(entry["point_name"], PointErrorKind(entry["result"]), "error")


def describe(result: PointValues | PointError) -> dict:
    kind = "values" if isinstance(result, PointValues) else result.kind.value
    return {"point_name": result.point_name, "result": kind}


@pytest.mark.parametrize("case", CASES, ids=[str(case["name"]) for case in CASES])
def test_fixture(case: dict) -> None:
    results = [build(entry) for entry in case["input"]["results"]]
    ordered = order_results(case["input"]["requested"], results)
    assert [describe(result) for result in ordered] == case["expected"]


def test_duplicated_requests_share_the_same_object() -> None:
    result = PointValues("A", ())
    first, second = order_results(["A", "a"], [result])
    assert first is result and second is result


def test_not_found_message() -> None:
    (error,) = order_results(["X"], [])
    assert error == PointError("X", PointErrorKind.NOT_FOUND, "PI Point not found: X")


def test_rejects_bare_str_and_bytes_requested() -> None:
    for bad in ("AB", b"AB", bytearray(b"AB")):
        with pytest.raises(TypeError):
            order_results(bad, [])  # type: ignore[arg-type]
