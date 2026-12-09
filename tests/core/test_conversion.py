import math
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fixture_data import load_fixture

from afsdk_wrapper.core import (
    DigitalState,
    InvalidArgumentError,
    PIValue,
    Quality,
    datetime_from_utc_seconds,
    interval_seconds,
    pi_value_from_parts,
    pi_values_from_parts,
    utc_seconds,
)

FIXTURE = load_fixture("utc_timestamp")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def special(value: object) -> float:
    return (
        {"nan": math.nan, "inf": math.inf, "-inf": -math.inf}[value]
        if isinstance(value, str)
        else float(value)
    )  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "case", FIXTURE["cases"], ids=[str(case["name"]) for case in FIXTURE["cases"]]
)
def test_datetime_from_utc_seconds_matches_fixture(case: dict) -> None:
    expected = case["expected"]
    actual = datetime_from_utc_seconds(case["input"]["seconds"])
    assert actual == EPOCH + timedelta(microseconds=expected["micros"])
    assert actual.isoformat().replace("+00:00", "Z") == expected["timestamp"]
    assert actual.tzinfo is UTC


@pytest.mark.parametrize(
    "case", FIXTURE["error_cases"], ids=[str(case["name"]) for case in FIXTURE["error_cases"]]
)
def test_datetime_from_utc_seconds_errors(case: dict) -> None:
    with pytest.raises(InvalidArgumentError):
        datetime_from_utc_seconds(special(case["input"]["seconds"]))


@pytest.mark.parametrize(
    "case",
    FIXTURE["to_seconds_cases"],
    ids=[str(case["name"]) for case in FIXTURE["to_seconds_cases"]],
)
def test_seconds_match_fixture(case: dict) -> None:
    micros = case["input"]["micros"]
    expected = case["expected"]["seconds"]
    assert interval_seconds(timedelta(microseconds=micros)) == expected
    assert utc_seconds(EPOCH + timedelta(microseconds=micros)) == expected


def test_utc_seconds_accepts_any_offset() -> None:
    jst = timezone(timedelta(hours=9))
    assert utc_seconds(datetime(2026, 1, 1, 9, tzinfo=jst)) == utc_seconds(
        datetime(2026, 1, 1, tzinfo=UTC)
    )
    with pytest.raises(InvalidArgumentError, match="timezone-aware"):
        utc_seconds(datetime(2026, 1, 1))
    with pytest.raises(TypeError):
        utc_seconds("2026-01-01")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        interval_seconds(1.5)  # type: ignore[arg-type]


def test_datetime_beyond_python_range_is_invalid() -> None:
    with pytest.raises(InvalidArgumentError, match="out of range"):
        datetime_from_utc_seconds(1e15)


def test_pi_value_from_parts() -> None:
    seconds = utc_seconds(datetime(2026, 1, 1, tzinfo=UTC))
    assert pi_value_from_parts(seconds, 1.5, 192) == PIValue(datetime(2026, 1, 1, tzinfo=UTC), 1.5)
    bad = pi_value_from_parts(seconds, DigitalState("No Data", 248), 0)
    assert (bad.quality, bad.value) == (Quality.BAD, DigitalState("No Data", 248))
    substituted = pi_value_from_parts(seconds, 1, 192 | 24 | 32768)
    assert (substituted.substituted, substituted.annotated) == (True, True)
    with pytest.raises(InvalidArgumentError):
        pi_value_from_parts(seconds, 1.0, -1)
    with pytest.raises(InvalidArgumentError):
        pi_value_from_parts(math.nan, 1.0, 192)
    with pytest.raises(TypeError):
        pi_value_from_parts(seconds, None, 192)  # type: ignore[arg-type]


def test_pi_values_from_parts() -> None:
    values = pi_values_from_parts([0.0, 1.0], [True, "text"], [192, 64])
    assert values == (
        PIValue(EPOCH, True),
        PIValue(EPOCH + timedelta(seconds=1), "text", Quality.QUESTIONABLE),
    )
    assert type(values[0].value) is bool
    assert pi_values_from_parts([], [], []) == ()
    with pytest.raises(InvalidArgumentError, match="same length"):
        pi_values_from_parts([0.0], [], [192])
