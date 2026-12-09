import math
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fixture_data import load_fixture

from afsdk_wrapper.core import (
    DigitalState,
    InvalidArgumentError,
    PIValue,
    PointValues,
    Quality,
    datetime_from_utc_seconds,
    interval_seconds,
    pi_value_from_parts,
    pi_values_from_parts,
    point_values_from_parts,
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
    # list 以外の列（tuple）でも同じ結果を返す
    assert pi_values_from_parts((0.0, 1.0), (1.5, 2), (192, 0)) == (
        PIValue(EPOCH, 1.5),
        PIValue(EPOCH + timedelta(seconds=1), 2, Quality.BAD),
    )
    assert pi_values_from_parts([], [], []) == ()
    with pytest.raises(InvalidArgumentError, match="same length"):
        pi_values_from_parts([0.0], [], [192])
    with pytest.raises(InvalidArgumentError, match="same length"):
        pi_values_from_parts((0.0,), (), (192,))


def test_point_values_from_parts() -> None:
    result = point_values_from_parts("Plant.Flow", [0.0, 1.0], [1.5, 2], [192, 64])
    assert result == PointValues(
        "Plant.Flow",
        (
            PIValue(EPOCH, 1.5),
            PIValue(EPOCH + timedelta(seconds=1), 2, Quality.QUESTIONABLE),
        ),
    )
    assert point_values_from_parts("Plant.Flow", [], [], []) == PointValues("Plant.Flow", ())
    with pytest.raises(InvalidArgumentError, match="same length"):
        point_values_from_parts("Plant.Flow", [0.0], [], [192])
    with pytest.raises(InvalidArgumentError, match="out of range"):
        point_values_from_parts("Plant.Flow", [253_402_300_800.0], [1.0], [192])
    with pytest.raises(TypeError):
        point_values_from_parts("Plant.Flow", [0.0], [None], [192])  # type: ignore[list-item]


def test_pi_value_accepts_primitive_subclasses() -> None:
    class SubFloat(float):
        pass

    class SubInt(int):
        pass

    class SubStr(str):
        pass

    assert pi_value_from_parts(0.0, SubFloat(1.5), 192).value == 1.5
    assert pi_value_from_parts(0.0, SubInt(3), 192).value == 3
    assert pi_value_from_parts(0.0, SubStr("ok"), 192).value == "ok"


@pytest.mark.parametrize(
    "case", FIXTURE["civil_cases"], ids=[str(case["name"]) for case in FIXTURE["civil_cases"]]
)
def test_civil_cases_match_python_datetime(case: dict) -> None:
    expected = case["expected"]
    civil = datetime(**expected, tzinfo=UTC)
    # 言語非依存データの期待値が Python の datetime と一致する
    assert civil == EPOCH + timedelta(microseconds=case["input"]["micros"])
    # UTC 以外のオフセット 0 のタイムゾーンは、マイクロ秒から UTC の datetime に作り直す
    other_utc = datetime(**expected, tzinfo=timezone(timedelta(0), "Z"))
    timestamp = PIValue(other_utc, 1.0).timestamp
    assert timestamp == civil
    assert timestamp.tzinfo is UTC


def test_pi_value_from_parts_timestamp_range_and_identity() -> None:
    lowest = pi_value_from_parts(-62_135_596_800.0, 1.0, 192)
    assert lowest.timestamp == datetime.min.replace(tzinfo=UTC)
    highest = pi_value_from_parts(253_402_300_799.0, 1.0, 192)
    assert highest.timestamp == datetime.max.replace(microsecond=0, tzinfo=UTC)
    # 時刻の datetime は最初の参照で作って保持する（同じオブジェクトを返す）
    assert highest.timestamp is highest.timestamp
    for seconds in (-62_135_596_801.0, 253_402_300_800.0):
        with pytest.raises(InvalidArgumentError, match="out of range"):
            pi_value_from_parts(seconds, 1.0, 192)
        with pytest.raises(InvalidArgumentError, match="out of range"):
            pi_values_from_parts([0.0, seconds], [1.0, 2.0], [192, 192])
