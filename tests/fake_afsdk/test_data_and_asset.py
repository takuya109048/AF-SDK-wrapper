from datetime import UTC, datetime

import pytest
from OSIsoft.AF.Asset import AFEnumerationValue, AFValue, AFValues, AFValueStatus
from OSIsoft.AF.Data import (
    AFBoundaryType,
    AFCalculationBasis,
    AFSummaryTypes,
    AFTimestampCalculation,
)
from OSIsoft.AF.Time import AFTime


def test_summary_types_match_reference_values() -> None:
    assert getattr(AFSummaryTypes, "None") == 0
    assert AFSummaryTypes.Total == 1
    assert AFSummaryTypes.PercentGood == 8192
    assert AFSummaryTypes.All == 24831
    assert AFSummaryTypes.Average | AFSummaryTypes.Maximum == 10


@pytest.mark.parametrize(
    ("member", "value"),
    [
        (AFCalculationBasis.TimeWeighted, 0),
        (AFCalculationBasis.EventWeightedIncludeBothEnds, 6),
        (AFTimestampCalculation.MostRecentTime, 2),
        (AFBoundaryType.Interpolated, 2),
        (AFValueStatus.Questionable, 64),
        (AFValueStatus.Annotated, 32768),
    ],
)
def test_enum_values_match_reference(member: int, value: int) -> None:
    assert member == value


@pytest.mark.parametrize(
    ("status", "is_good", "questionable", "substituted", "annotated"),
    [
        (AFValueStatus.Good, True, False, False, False),
        (AFValueStatus.Bad, False, False, False, False),
        (AFValueStatus.Questionable, True, True, False, False),
        (AFValueStatus.Good | AFValueStatus.Substituted, True, False, True, False),
        (AFValueStatus.Good | AFValueStatus.Annotated, True, False, False, True),
    ],
)
def test_value_quality_is_derived_from_status(
    status: AFValueStatus, is_good: bool, questionable: bool, substituted: bool, annotated: bool
) -> None:
    value = AFValue(1.0, None, None, status)
    assert (value.IsGood, value.Questionable, value.Substituted, value.Annotated) == (
        is_good,
        questionable,
        substituted,
        annotated,
    )


def test_value_defaults_to_good() -> None:
    timestamp = AFTime(datetime(2026, 1, 1, tzinfo=UTC))
    value = AFValue(12.5, timestamp)
    assert value.Value == 12.5
    assert value.Timestamp == timestamp
    assert value.Status == AFValueStatus.Good
    assert value.UOM is None


def test_enumeration_value() -> None:
    no_data = AFEnumerationValue("No Data", 248)
    assert (no_data.Name, no_data.Value, no_data.ToString()) == ("No Data", 248, "No Data")


def test_values_collection() -> None:
    values = AFValues([AFValue(1.0), AFValue(2.0)])
    values.Add(AFValue(3.0))
    assert values.Count == 3 == len(values)
    assert [v.Value for v in values] == [1.0, 2.0, 3.0]
    assert values[1].Value == 2.0
