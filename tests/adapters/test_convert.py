from datetime import UTC, datetime, timedelta, timezone

import pytest
from afsdk_fake import set_environment
from OSIsoft.AF.Asset import AFEnumerationValue, AFValue, AFValues, AFValueStatus
from OSIsoft.AF.Data import AFSummaryTypes
from OSIsoft.AF.PI import PIException, PIPointType
from OSIsoft.AF.Time import AFTime
from System.Collections.Generic import List

from afsdk_wrapper.adapters import convert
from afsdk_wrapper.core import DigitalState, InvalidArgumentError, PIValue, Quality, SummaryType

JST = timezone(timedelta(hours=9))


@pytest.mark.parametrize(
    "time",
    [
        datetime(2026, 1, 1, 9, 30, 15, 123456, tzinfo=JST),
        datetime(1999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        datetime(1960, 1, 1, tzinfo=UTC),
    ],
)
def test_datetime_round_trip(time: datetime) -> None:
    assert convert.to_datetime(convert.to_af_time(time)) == time.astimezone(UTC)


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(InvalidArgumentError):
        convert.to_af_time(datetime(2026, 1, 1))


def test_pi_time_string_is_parsed_by_af_sdk() -> None:
    with set_environment(now=datetime(2026, 1, 2, tzinfo=UTC)):
        assert convert.to_datetime(convert.to_af_time("*-1d")) == datetime(2026, 1, 1, tzinfo=UTC)


def test_time_range_strings_use_relative_rules() -> None:
    time_range = convert.to_af_time_range("2026-01-01T00:00:00Z", "+2h")
    assert convert.to_datetime(time_range.EndTime) == datetime(2026, 1, 1, 2, tzinfo=UTC)


def test_mixed_time_range() -> None:
    with set_environment(now=datetime(2026, 1, 2, tzinfo=UTC)):
        time_range = convert.to_af_time_range(datetime(2026, 1, 1, tzinfo=UTC), "*")
    assert convert.to_datetime(time_range.EndTime) == datetime(2026, 1, 2, tzinfo=UTC)


def test_time_span() -> None:
    start = AFTime(datetime(2026, 1, 1, tzinfo=UTC))
    for interval in (timedelta(minutes=90), "1h30m"):
        moved = convert.to_af_time_span(interval).Add(start)
        assert convert.to_datetime(moved) == datetime(2026, 1, 1, 1, 30, tzinfo=UTC)


def test_summary_types() -> None:
    combined = convert.to_af_summary_types({SummaryType.COUNT, SummaryType.AVERAGE})
    assert combined == AFSummaryTypes.Average | AFSummaryTypes.Count
    assert convert.to_summary_type(AFSummaryTypes.PercentGood) == SummaryType.PERCENT_GOOD
    with pytest.raises(InvalidArgumentError):
        convert.to_af_summary_types([])


def test_pi_value() -> None:
    time = AFTime(datetime(2026, 1, 1, tzinfo=UTC))
    bad = AFValue(AFEnumerationValue("No Data", 248), time, None, AFValueStatus.Bad)
    substituted = AFValue(1.5, time, None, AFValueStatus.Good | AFValueStatus.Substituted)
    assert convert.to_pi_value(bad) == PIValue(
        datetime(2026, 1, 1, tzinfo=UTC), DigitalState("No Data", 248), Quality.BAD
    )
    assert convert.to_pi_value(substituted).substituted is True


def test_wrapped_error() -> None:
    error_value = AFValue(PIException("boom"), None, None, AFValueStatus.Bad)
    wrapped = AFValues([error_value])
    error = convert.wrapped_error(wrapped)
    assert error is not None and error.message == "boom"
    good = AFValues([AFValue(1.0, AFTime(datetime(2026, 1, 1, tzinfo=UTC)))])
    assert convert.wrapped_error(good) is None


def test_net_lists_are_dotnet_collections() -> None:
    names = convert.to_string_list(name for name in ["A", "B"])
    assert isinstance(names, List) and list(names) == ["A", "B"]
    time = datetime(2026, 1, 1, tzinfo=UTC)
    times = convert.to_af_time_list([time, "2026-01-02T00:00:00Z"])
    assert isinstance(times, List)
    assert [convert.to_datetime(t) for t in times] == [time, datetime(2026, 1, 2, tzinfo=UTC)]


def test_enum_value() -> None:
    assert convert.enum_value(PIPointType.Float32) == 12
    assert convert.enum_value(AFValueStatus.Good | AFValueStatus.Annotated) == 32960


def test_core_af_values_match_fake_enums() -> None:
    """core（Rust）の対応表の値が、疑似 AF SDK の列挙型（リファレンス記載の値）と一致する。"""
    from OSIsoft.AF.Data import (
        AFBoundaryType,
        AFCalculationBasis,
        AFRetrievalMode,
        AFTimestampCalculation,
    )

    from afsdk_wrapper.core import (
        BoundaryType,
        CalculationBasis,
        PointType,
        RetrievalMode,
        TimestampCalculation,
    )

    def pascal(name: str) -> str:
        return "".join(part.capitalize() for part in name.split("_"))

    for point_type in PIPointType:
        assert convert.to_point_type(point_type) == PointType(point_type.name.lower())
    for summary_type in AFSummaryTypes:
        if summary_type.name in {"None", "TotalWithUOM", "All", "AllForNonNumeric"}:
            continue
        assert convert.to_summary_type(summary_type).name.replace("_", "") == (
            summary_type.name.upper()
        )
    for basis in CalculationBasis.__dict__.values():
        if isinstance(basis, CalculationBasis):
            assert convert.to_af_calculation_basis(basis) is getattr(
                AFCalculationBasis, pascal(basis.value)
            )
    for timestamp in TimestampCalculation.__dict__.values():
        if isinstance(timestamp, TimestampCalculation):
            assert convert.to_af_timestamp_calculation(timestamp) is getattr(
                AFTimestampCalculation, pascal(timestamp.value)
            )
    for boundary in BoundaryType.__dict__.values():
        if isinstance(boundary, BoundaryType):
            assert convert.to_af_boundary_type(boundary) is getattr(
                AFBoundaryType, pascal(boundary.value)
            )
    from OSIsoft.AF.PI import PIPageType

    from afsdk_wrapper.core import PageType

    for mode in RetrievalMode.__dict__.values():
        if isinstance(mode, RetrievalMode):
            expected = getattr(AFRetrievalMode, pascal(mode.value))
            assert convert.to_af_retrieval_mode(mode) is expected
    for page_type in PageType.__dict__.values():
        if isinstance(page_type, PageType):
            expected_page = getattr(PIPageType, pascal(page_type.value))
            assert convert.to_af_page_type(page_type) is expected_page


def test_net_time_span() -> None:
    from System import TimeSpan

    span = convert.to_net_time_span(timedelta(seconds=90, milliseconds=500))
    assert isinstance(span, TimeSpan)
    assert span.TotalSeconds == 90.5


def test_unknown_point_type_value_is_invalid_argument() -> None:
    with pytest.raises(InvalidArgumentError):
        convert.to_point_type(7)
