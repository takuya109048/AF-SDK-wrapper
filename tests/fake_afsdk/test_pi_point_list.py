from datetime import UTC, datetime

import pytest
from afsdk_fake import set_environment
from afsdk_fake.exceptions import (
    ArgumentException,
    ArgumentNullException,
    ArgumentOutOfRangeException,
    FakeNotSupportedError,
)
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF import AFListResults
from OSIsoft.AF.Asset import AFValues, AFValueStatus
from OSIsoft.AF.Data import (
    AFBoundaryType,
    AFCalculationBasis,
    AFRetrievalMode,
    AFSummaryTypes,
    AFTimestampCalculation,
)
from OSIsoft.AF.PI import (
    PIException,
    PIPageType,
    PIPagingConfiguration,
    PIPoint,
    PIPointList,
    PIServer,
)
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan
from System.Collections.Generic import List


def t(hour: int) -> datetime:
    return datetime(2026, 1, 1, hour, tzinfo=UTC)


RANGE = AFTimeRange(AFTime(t(1)), AFTime(t(3)))
PAGING = PIPagingConfiguration(PIPageType.TagCount, 1000)
ONE_HOUR = AFTimeSpan.Parse("1h")


@pytest.fixture(autouse=True)
def _servers() -> None:
    register_server(
        "S",
        (
            FakePoint("A", events=(FakeEvent(t(1), 1.0), FakeEvent(t(2), 2.0))),
            FakePoint("B", events=(FakeEvent(t(1), 10.0),)),
            FakePoint("Broken", events=(FakeEvent(t(1), 0.0),), error="point is not available"),
        ),
    )
    register_server("Other", (FakePoint("C"),))


def points(*names: str) -> PIPointList:
    return PIPointList(PIPoint.FindPIPoints(PIServer("S"), List(names)))


def names(results: list[AFValues]) -> list[str]:
    names = []
    for values in results:
        assert values.PIPoint is not None
        names.append(values.PIPoint.Name)
    return names


def assert_error_values(values: AFValues, message: str) -> None:
    (value,) = list(values)
    assert isinstance(value.Value, PIException)
    assert str(value.Value) == message
    assert value.Status == AFValueStatus.Bad
    assert value.PIPoint == values.PIPoint


class TestPIPointList:
    def test_collection(self) -> None:
        a, b = PIPoint.FindPIPoints(PIServer("S"), List(["A", "B"]))
        point_list = PIPointList()
        assert point_list.Add(a) == 0
        point_list.AddRange(List([b, a]))
        assert (point_list.Count, len(point_list)) == (3, 3)
        assert list(point_list) == [a, b, a]
        assert point_list[1] == b and point_list.Contains(b)
        point_list[1] = a
        assert list(point_list) == [a, a, a]
        point_list.Clear()
        assert point_list.Count == 0

    def test_paging_configuration(self) -> None:
        paging = PIPagingConfiguration(PIPageType.EventCount, 5000)
        assert (paging.PageType, paging.PageSize) == (PIPageType.EventCount, 5000)
        assert (int(PIPageType.TagCount), int(PIPageType.EventCount)) == (0, 2)


class TestBulkValues:
    def test_recorded_values_in_first_appearance_order_without_duplicates(self) -> None:
        results = points("B", "A", "B").RecordedValues(
            RANGE, AFBoundaryType.Inside, None, False, PAGING
        )
        assert names(results) == ["B", "A"]
        assert [value.Value for value in results[1]] == [1.0, 2.0]

    def test_recorded_values_max_count(self) -> None:
        (result,) = points("A").RecordedValues(RANGE, AFBoundaryType.Inside, None, False, PAGING, 1)
        assert [value.Value for value in result] == [1.0]

    def test_interpolated_values(self) -> None:
        results = points("A", "B").InterpolatedValues(RANGE, ONE_HOUR, None, False, PAGING)
        assert [[value.Value for value in values] for values in results] == [
            [1.0, 2.0, 2.0],
            [10.0, 10.0, 10.0],
        ]

    def test_interpolated_values_at_times(self) -> None:
        times = List([AFTime(t(2)), AFTime(t(1))])
        results = points("A", "B").InterpolatedValuesAtTimes(times, None, False, PAGING)
        assert [[value.Value for value in values] for values in results] == [
            [2.0, 1.0],
            [10.0, 10.0],
        ]

    def test_recorded_values_by_count(self) -> None:
        results = points("B", "A", "B").RecordedValuesByCount(
            AFTime(t(2)), 2, False, AFBoundaryType.Inside, None, False, PAGING
        )
        assert names(results) == ["B", "A"]
        assert [[value.Value for value in values] for values in results] == [
            [10.0],
            [2.0, 1.0],
        ]

    def test_interpolated_values_by_count(self) -> None:
        results = points("A", "B").InterpolatedValuesByCount(RANGE, 3, None, False, PAGING)
        assert [[value.Value for value in values] for values in results] == [
            [1.0, 2.0, 2.0],
            [10.0, 10.0, 10.0],
        ]

    def test_point_error_is_wrapped(self) -> None:
        point_list = points("Broken", "A")
        calls = [
            point_list.RecordedValues(RANGE, AFBoundaryType.Inside, None, False, PAGING),
            point_list.RecordedValuesByCount(
                AFTime(t(1)), 2, True, AFBoundaryType.Inside, None, False, PAGING
            ),
            point_list.InterpolatedValues(RANGE, ONE_HOUR, None, False, PAGING),
            point_list.InterpolatedValuesByCount(RANGE, 2, None, False, PAGING),
            point_list.InterpolatedValuesAtTimes(List([AFTime(t(1))]), None, False, PAGING),
        ]
        for results in calls:
            assert names(results) == ["Broken", "A"]
            assert_error_values(results[0], "point is not available")
            assert all(value.IsGood for value in results[1])

    def test_point_error_is_raised_by_single_point_call(self) -> None:
        (broken,) = points("Broken")
        with pytest.raises(PIException, match="point is not available"):
            broken.InterpolatedValue(AFTime(t(1)))

    def test_invalid_arguments_affect_entire_call(self) -> None:
        point_list = points("Broken", "A")
        with pytest.raises(ArgumentOutOfRangeException):
            point_list.RecordedValues(RANGE, AFBoundaryType.Inside, None, False, PAGING, -1)
        with pytest.raises(ArgumentException):
            point_list.RecordedValuesByCount(
                AFTime(t(1)), 0, True, AFBoundaryType.Inside, None, False, PAGING
            )
        with pytest.raises(ArgumentException):
            point_list.InterpolatedValues(RANGE, AFTimeSpan.Parse("0s"), None, False, PAGING)
        with pytest.raises(ArgumentException):
            point_list.InterpolatedValuesByCount(RANGE, 0, None, False, PAGING)
        with pytest.raises(ArgumentException):
            times = List([AFTime(t(1)), AFTime(t(3)), AFTime(t(2))])
            point_list.InterpolatedValuesAtTimes(times, None, False, PAGING)
        with pytest.raises(ArgumentNullException):
            point_list.InterpolatedValuesAtTimes(None, None, False, PAGING)

    def test_paging_config_is_required(self) -> None:
        with pytest.raises(ArgumentNullException):
            points("A").RecordedValues(RANGE, AFBoundaryType.Inside, None, False, None)
        with pytest.raises(ArgumentNullException):
            points("A").RecordedValuesByCount(
                AFTime(t(1)), 1, True, AFBoundaryType.Inside, None, False, None
            )
        with pytest.raises(ArgumentNullException):
            points("A").InterpolatedValuesByCount(RANGE, 1, None, False, None)

    def test_empty_list(self) -> None:
        assert PIPointList().InterpolatedValues(RANGE, ONE_HOUR, None, False, PAGING) == []
        assert (
            PIPointList().RecordedValuesByCount(
                AFTime(t(1)), 1, True, AFBoundaryType.Inside, None, False, PAGING
            )
            == []
        )
        assert PIPointList().InterpolatedValuesByCount(RANGE, 2, None, False, PAGING) == []
        with pytest.raises(ArgumentException):
            PIPointList().RecordedValuesByCount(
                AFTime(t(1)), 0, True, AFBoundaryType.Inside, None, False, PAGING
            )
        with pytest.raises(ArgumentException):
            PIPointList().InterpolatedValuesByCount(RANGE, 0, None, False, PAGING)

    def test_multiple_servers_are_not_supported(self) -> None:
        point_list = points("A")
        point_list.AddRange(PIPoint.FindPIPoints(PIServer("Other"), List(["C"])))
        with pytest.raises(FakeNotSupportedError):
            point_list.InterpolatedValues(RANGE, ONE_HOUR, None, False, PAGING)


class TestBulkSummaries:
    TYPES = AFSummaryTypes.Average | AFSummaryTypes.Count

    def summaries(self, point_list: PIPointList) -> list[dict[AFSummaryTypes, AFValues]]:
        return point_list.Summaries(
            RANGE,
            ONE_HOUR,
            self.TYPES,
            AFCalculationBasis.TimeWeighted,
            AFTimestampCalculation.Auto,
            PAGING,
        )

    def test_summaries(self) -> None:
        results = self.summaries(points("A", "B", "A"))
        assert len(results) == 2
        first = results[0]
        assert list(first.Keys) == [AFSummaryTypes.Average, AFSummaryTypes.Count]
        assert first[AFSummaryTypes.Average].PIPoint is not None
        assert first[AFSummaryTypes.Average].PIPoint.Name == "A"
        assert [v.Value for v in first[AFSummaryTypes.Average]] == [pytest.approx(1.5), 2.0]
        assert [v.Value for v in results[1][AFSummaryTypes.Average]] == [10.0, 10.0]

    def test_point_error_is_wrapped_for_each_summary_type(self) -> None:
        broken, a = self.summaries(points("Broken", "A"))
        assert list(broken.Keys) == [AFSummaryTypes.Average, AFSummaryTypes.Count]
        for values in broken.Values:
            assert_error_values(values, "point is not available")
        assert len(a[AFSummaryTypes.Count]) == 2

    def test_none_summary_type(self) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            points("Broken").Summaries(
                RANGE,
                ONE_HOUR,
                getattr(AFSummaryTypes, "None"),
                AFCalculationBasis.TimeWeighted,
                AFTimestampCalculation.Auto,
                PAGING,
            )


class TestBulkSingleValues:
    def test_current_recorded_and_interpolated_preserve_list_order(self) -> None:
        point_list = points("B", "A", "B")
        with set_environment(now=t(2)):
            current = point_list.CurrentValue()
        assert isinstance(current, AFListResults)
        assert not current.HasErrors and current.Count == 3
        assert [v.Value for v in current.Results] == [10.0, 2.0, 10.0]
        assert [v.Value for v in current] == [10.0, 2.0, 10.0]

        recorded = point_list.RecordedValue(AFTime(t(1)), AFRetrievalMode.Exact)
        assert [v.Value for v in recorded.Results] == [10.0, 1.0, 10.0]

        interp = point_list.InterpolatedValue(AFTime(t(1)))
        assert [v.Value for v in interp.Results] == [10.0, 1.0, 10.0]

    def test_point_error_is_in_errors_and_wrapped_in_results(self) -> None:
        point_list = points("Broken", "A")
        (broken_point, _) = point_list
        with set_environment(now=t(2)):
            calls = [
                point_list.CurrentValue(),
                point_list.RecordedValue(AFTime(t(1)), AFRetrievalMode.AtOrBefore),
                point_list.InterpolatedValue(AFTime(t(1))),
            ]
        for list_results in calls:
            assert list_results.HasErrors
            assert list_results.Errors.Count == 1
            assert isinstance(list_results.Errors[broken_point], PIException)
            first, second = list(list_results.Results)
            assert isinstance(first.Value, PIException)
            assert first.Status == AFValueStatus.Bad
            assert first.PIPoint == broken_point
            assert second.IsGood

    def test_empty_and_multiple_servers(self) -> None:
        empty = PIPointList().CurrentValue()
        assert empty.Count == 0 and not empty.HasErrors

        point_list = points("A")
        point_list.AddRange(PIPoint.FindPIPoints(PIServer("Other"), List(["C"])))
        with pytest.raises(FakeNotSupportedError):
            point_list.CurrentValue()
