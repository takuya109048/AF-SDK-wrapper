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


def test_to_af_time_and_span_translate_net_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    from System import ArgumentOutOfRangeException, OverflowException

    def fail_af_time(*args: object) -> object:
        del args
        raise ArgumentOutOfRangeException("time out of AFTime range")

    def fail_af_time_range(*args: object) -> object:
        del args
        raise OverflowException("range overflow")

    def fail_af_time_span(*args: object) -> object:
        del args
        raise OverflowException("span overflow")

    monkeypatch.setattr(convert, "AFTime", fail_af_time)
    with pytest.raises(InvalidArgumentError, match="time out of AFTime range"):
        convert.to_af_time(datetime(2026, 1, 1, tzinfo=UTC))

    monkeypatch.setattr(convert, "AFTimeRange", fail_af_time_range)
    monkeypatch.setattr(convert, "AFTime", AFTime)
    with pytest.raises(InvalidArgumentError, match="range overflow"):
        convert.to_af_time_range(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC))

    monkeypatch.setattr(convert, "AFTimeSpan", fail_af_time_span)
    with pytest.raises(InvalidArgumentError, match="span overflow"):
        convert.to_af_time_span(timedelta(seconds=10))


def test_wrapped_value_error_prefers_net_message_property() -> None:
    class _NetExceptionWithMessage(PIException):
        @property
        def Message(self) -> str:
            return "pure message"

        def __str__(self) -> str:
            return "OSIsoft.AF.PI.PIException: pure message\n   at OSIsoft.AF.PI.Read()"

    error_value = AFValue(_NetExceptionWithMessage("pure message"), None, None, AFValueStatus.Bad)
    error = convert.wrapped_value_error(error_value)
    assert error is not None
    assert error.message == "pure message"


def test_to_point_columns_converts_decimal_and_net_decimal_as_numeric(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from decimal import Decimal

    from afsdk_wrapper.core import COLUMN_FLAG_NUMERIC

    class _FakeNetDecimal:
        def __init__(self, raw: str) -> None:
            self._dec = Decimal(raw)

        def __float__(self) -> float:
            return float(self._dec)

    class _FakeConvert:
        @staticmethod
        def ToInt32(value: object) -> int:
            from System import Convert

            return Convert.ToInt32(value)

        @staticmethod
        def ToDouble(value: object) -> float:
            assert isinstance(value, _FakeNetDecimal)
            return float(value)

    monkeypatch.setattr(convert, "_NET_DECIMAL", _FakeNetDecimal, raising=False)
    monkeypatch.setattr(convert, "Convert", _FakeConvert)

    t0 = AFTime(datetime(2026, 1, 1, tzinfo=UTC))
    t1 = AFTime(datetime(2026, 1, 1, 1, tzinfo=UTC))
    values = AFValues([AFValue(Decimal("12.5"), t0), AFValue(_FakeNetDecimal("34.25"), t1)])
    cols = convert.to_point_columns("Plant.Dec", values)
    assert cols.values.tolist() == [12.5, 34.25]
    assert cols.flags.tolist() == [COLUMN_FLAG_NUMERIC, COLUMN_FLAG_NUMERIC]


def test_summaries_and_summary_error_fallback_point_name_across_entries() -> None:
    from afsdk_fake.server import FakePoint, register_server
    from OSIsoft.AF.PI import PIPoint, PIServers
    from System.Collections.Generic import Dictionary

    register_server("PIDA_SUM_ERR", (FakePoint("Plant.Partial"),))
    server = PIServers()["PIDA_SUM_ERR"]
    assert server is not None
    (point,) = list(PIPoint.FindPIPoints(server, convert.to_string_list(["Plant.Partial"]), None))
    t0 = AFTime(datetime(2026, 1, 1, tzinfo=UTC))

    # 1 種目目はエラー（AFValues.PIPoint も AFValue.PIPoint も None）、2 種目目のみ PIPoint あり
    err_values = AFValues([AFValue(PIException("partial fail"), None, None, AFValueStatus.Bad)])
    ok_values = AFValues([AFValue(1.0, t0)])
    ok_values.PIPoint = point
    summaries_dict: Dictionary[AFSummaryTypes, AFValues] = Dictionary()
    summaries_dict.Add(AFSummaryTypes.Average, err_values)
    summaries_dict.Add(AFSummaryTypes.Maximum, ok_values)
    err = convert.summaries_error(summaries_dict)
    assert err is not None
    assert err.point_name == "Plant.Partial"
    assert err.message == "partial fail"

    # Summary（AFValue）でも同様に他種別からタグ名を補完する
    err_val = AFValue(PIException("summary fail"), None, None, AFValueStatus.Bad)
    ok_val = AFValue(1.0, t0)
    ok_val.PIPoint = point
    summary_dict: Dictionary[AFSummaryTypes, AFValue] = Dictionary()
    summary_dict.Add(AFSummaryTypes.Average, err_val)
    summary_dict.Add(AFSummaryTypes.Maximum, ok_val)
    err2 = convert.summary_error(summary_dict)
    assert err2 is not None
    assert err2.point_name == "Plant.Partial"
    assert err2.message == "summary fail"
