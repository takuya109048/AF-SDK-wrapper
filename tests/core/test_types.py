from datetime import UTC, datetime, timedelta, timezone

import pytest

from afsdk_wrapper.core import (
    AttributeInfo,
    AttributeValue,
    DigitalState,
    ElementInfo,
    InvalidArgumentError,
    PIValue,
    Quality,
)


def test_value_defaults() -> None:
    value = PIValue(datetime(2026, 1, 1, tzinfo=UTC), 1.5)
    assert (value.quality, value.substituted, value.annotated) == (Quality.GOOD, False, False)


def test_values_are_immutable_and_comparable() -> None:
    state = DigitalState("No Data", 248)
    a = PIValue(datetime(2026, 1, 1, tzinfo=UTC), state, Quality.BAD)
    b = PIValue(datetime(2026, 1, 1, tzinfo=UTC), DigitalState("No Data", 248), Quality.BAD)
    assert a == b and hash(a) == hash(b)
    with pytest.raises(AttributeError):
        a.value = 1.0  # type: ignore[misc]


def test_zero_offset_timezone_is_accepted() -> None:
    PIValue(datetime(2026, 1, 1, tzinfo=timezone(timedelta(0))), 1)


@pytest.mark.parametrize(
    "timestamp",
    [datetime(2026, 1, 1), datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=9)))],
)
def test_timestamp_must_be_utc(timestamp: datetime) -> None:
    with pytest.raises(InvalidArgumentError):
        PIValue(timestamp, 1.0)


def test_af_types_are_immutable_and_comparable() -> None:
    element = ElementInfo("Pump01", "\\\\AF01\\Plant\\Pump01", "", False)
    attribute = AttributeInfo("Flow", f"{element.path}|Flow", "", False, None)
    assert element == ElementInfo("Pump01", element.path, "", False)
    assert hash(attribute) == hash(AttributeInfo("Flow", attribute.path, "", False, None))
    assert AttributeValue(attribute.path, None).value is None
    with pytest.raises(AttributeError):
        element.name = "x"  # type: ignore[misc]
