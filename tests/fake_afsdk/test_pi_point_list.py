from datetime import UTC, datetime, timedelta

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
from OSIsoft.AF.Asset import AFValue, AFValues, AFValueStatus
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
from System import (
    AggregateException,
    InvalidOperationException,
    OperationCanceledException,
    TimeSpan,
)
from System.Collections.Generic import Dictionary, List


def t(hour: int) -> datetime:
    return datetime(2026, 1, 1, hour, tzinfo=UTC)


RANGE = AFTimeRange(AFTime(t(1)), AFTime(t(3)))
ONE_HOUR = AFTimeSpan.Parse("1h")


def make_paging() -> PIPagingConfiguration:
    return PIPagingConfiguration(PIPageType.TagCount, 1000)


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


def points(*names: str, server: str = "S") -> PIPointList:
    return PIPointList(PIPoint.FindPIPoints(PIServer(server), List(names)))


def names(results: list[AFValues]) -> list[str]:
    result_names = []
    for values in results:
        assert values.PIPoint is not None
        result_names.append(values.PIPoint.Name)
    return result_names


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


class TestPIPagingConfiguration:
    def test_two_arg_constructor_defaults(self) -> None:
        paging = PIPagingConfiguration(PIPageType.EventCount, 5000)
        assert (paging.PageType, paging.PageSize) == (PIPageType.EventCount, 5000)
        assert (int(PIPageType.TagCount), int(PIPageType.EventCount)) == (0, 2)
        assert paging.MaximumRetries == 5
        assert paging.OperationTimeoutOverride is None
        assert paging.KeepAliveTimeout is None
        assert paging.BulkPayloadPercentThreshold is None
        assert paging.Error is None

    def test_timeout_overload_positional_and_keyword(self) -> None:
        op_timeout = TimeSpan.FromSeconds(120)
        keep_alive = TimeSpan.FromSeconds(30)
        paging = PIPagingConfiguration(PIPageType.EventCount, 50000, op_timeout, keep_alive, 80)
        assert paging.MaximumRetries == 5
        assert paging.OperationTimeoutOverride == op_timeout
        assert paging.KeepAliveTimeout == keep_alive
        assert paging.BulkPayloadPercentThreshold == 80

        partial = PIPagingConfiguration(PIPageType.TagCount, 100, None, keep_alive)
        assert partial.OperationTimeoutOverride is None
        assert partial.KeepAliveTimeout == keep_alive
        assert partial.BulkPayloadPercentThreshold is None

        kw = PIPagingConfiguration(
            PIPageType.EventCount,
            1000,
            operationTimeoutOverride=op_timeout,
            bulkPayloadPercentThreshold=100,
        )
        assert kw.OperationTimeoutOverride == op_timeout
        assert kw.BulkPayloadPercentThreshold == 100

    def test_maximum_retries_overload_positional_and_keyword(self) -> None:
        op_timeout = TimeSpan.FromSeconds(90)
        keep_alive = TimeSpan.FromSeconds(15)
        paging = PIPagingConfiguration(PIPageType.EventCount, 10000, 3, op_timeout, keep_alive, 1)
        assert paging.MaximumRetries == 3
        assert paging.OperationTimeoutOverride == op_timeout
        assert paging.KeepAliveTimeout == keep_alive
        assert paging.BulkPayloadPercentThreshold == 1

        zero_retries = PIPagingConfiguration(PIPageType.TagCount, 100, 0)
        assert zero_retries.MaximumRetries == 0

        kw = PIPagingConfiguration(PIPageType.TagCount, 100, maximumRetries=2)
        assert kw.MaximumRetries == 2

    def test_property_setters_and_readonly_error(self) -> None:
        paging = make_paging()
        paging.PageType = PIPageType.EventCount
        paging.PageSize = 20000
        paging.MaximumRetries = 0
        paging.OperationTimeoutOverride = TimeSpan.FromSeconds(45)
        paging.KeepAliveTimeout = TimeSpan.FromSeconds(10)
        paging.BulkPayloadPercentThreshold = 75
        assert (paging.PageType, paging.PageSize, paging.MaximumRetries) == (
            PIPageType.EventCount,
            20000,
            0,
        )
        assert paging.OperationTimeoutOverride == TimeSpan.FromSeconds(45)
        assert paging.KeepAliveTimeout == TimeSpan.FromSeconds(10)
        assert paging.BulkPayloadPercentThreshold == 75

        paging.OperationTimeoutOverride = None
        paging.KeepAliveTimeout = None
        paging.BulkPayloadPercentThreshold = None
        assert paging.OperationTimeoutOverride is None
        assert paging.KeepAliveTimeout is None
        assert paging.BulkPayloadPercentThreshold is None

        with pytest.raises(AttributeError):
            paging.Error = PIException("cannot set")  # type: ignore[misc]

    @pytest.mark.parametrize("page_size", [0, -10])
    def test_invalid_page_size(self, page_size: int) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            PIPagingConfiguration(PIPageType.TagCount, page_size)
        paging = make_paging()
        with pytest.raises(ArgumentOutOfRangeException):
            paging.PageSize = page_size

    def test_invalid_maximum_retries(self) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            PIPagingConfiguration(PIPageType.TagCount, 100, -1)
        paging = make_paging()
        with pytest.raises(ArgumentOutOfRangeException):
            paging.MaximumRetries = -1

    def test_timespan_validation_and_timedelta_rejection(self) -> None:
        with pytest.raises(FakeNotSupportedError):
            PIPagingConfiguration(
                PIPageType.TagCount,
                100,
                timedelta(seconds=30),  # type: ignore[arg-type]
            )
        with pytest.raises(FakeNotSupportedError):
            PIPagingConfiguration(
                PIPageType.TagCount,
                100,
                keepAliveTimeout=timedelta(seconds=10),  # type: ignore[arg-type]
            )
        with pytest.raises(ArgumentOutOfRangeException):
            PIPagingConfiguration(PIPageType.TagCount, 100, TimeSpan.Zero)
        with pytest.raises(ArgumentOutOfRangeException):
            PIPagingConfiguration(PIPageType.TagCount, 100, TimeSpan.FromSeconds(-5))
        with pytest.raises(ArgumentOutOfRangeException):
            PIPagingConfiguration(PIPageType.TagCount, 100, None, TimeSpan.Zero)

        paging = make_paging()
        with pytest.raises(FakeNotSupportedError):
            paging.OperationTimeoutOverride = timedelta(seconds=5)  # type: ignore[assignment]
        with pytest.raises(ArgumentOutOfRangeException):
            paging.KeepAliveTimeout = TimeSpan.FromSeconds(0)

    @pytest.mark.parametrize("threshold", [0, -1, 101])
    def test_invalid_bulk_payload_percent_threshold(self, threshold: int) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            PIPagingConfiguration(PIPageType.TagCount, 100, bulkPayloadPercentThreshold=threshold)
        paging = make_paging()
        with pytest.raises(ArgumentOutOfRangeException):
            paging.BulkPayloadPercentThreshold = threshold

    def test_invalid_page_type_and_argument_errors(self) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            PIPagingConfiguration(99, 100)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            PIPagingConfiguration(PIPageType.TagCount, True)
        with pytest.raises(TypeError):
            PIPagingConfiguration(
                PIPageType.TagCount,
                100,
                1,
                None,
                None,
                None,
                None,  # type: ignore[call-overload]
            )
        with pytest.raises(TypeError):
            PIPagingConfiguration(
                PIPageType.TagCount,
                100,
                1,
                maximumRetries=2,  # type: ignore[call-overload]
            )


class TestBulkValues:
    def test_recorded_values_in_first_appearance_order_without_duplicates(self) -> None:
        results = list(
            points("B", "A", "B").RecordedValues(
                RANGE, AFBoundaryType.Inside, None, False, make_paging()
            )
        )
        assert names(results) == ["B", "A"]
        assert [value.Value for value in results[1]] == [1.0, 2.0]

    def test_recorded_values_max_count(self) -> None:
        (result,) = points("A").RecordedValues(
            RANGE, AFBoundaryType.Inside, None, False, make_paging(), 1
        )
        assert [value.Value for value in result] == [1.0]

    def test_interpolated_values(self) -> None:
        results = points("A", "B").InterpolatedValues(RANGE, ONE_HOUR, None, False, make_paging())
        assert [[value.Value for value in values] for values in results] == [
            [1.0, 2.0, 2.0],
            [10.0, 10.0, 10.0],
        ]

    def test_interpolated_values_at_times(self) -> None:
        times = List([AFTime(t(2)), AFTime(t(1))])
        results = points("A", "B").InterpolatedValuesAtTimes(times, None, False, make_paging())
        assert [[value.Value for value in values] for values in results] == [
            [2.0, 1.0],
            [10.0, 10.0],
        ]

    def test_recorded_values_by_count(self) -> None:
        results = list(
            points("B", "A", "B").RecordedValuesByCount(
                AFTime(t(2)), 2, False, AFBoundaryType.Inside, None, False, make_paging()
            )
        )
        assert names(results) == ["B", "A"]
        assert [[value.Value for value in values] for values in results] == [
            [10.0],
            [2.0, 1.0],
        ]

    def test_interpolated_values_by_count(self) -> None:
        results = points("A", "B").InterpolatedValuesByCount(RANGE, 3, None, False, make_paging())
        assert [[value.Value for value in values] for values in results] == [
            [1.0, 2.0, 2.0],
            [10.0, 10.0, 10.0],
        ]

    def test_plot_values(self) -> None:
        results = list(points("B", "A", "B").PlotValues(RANGE, 2, make_paging()))
        assert names(results) == ["B", "A"]
        assert [[value.Value for value in values] for values in results] == [
            [10.0],
            [1.0, 2.0],
        ]

    def test_point_error_is_wrapped(self) -> None:
        point_list = points("Broken", "A")
        calls = [
            point_list.RecordedValues(RANGE, AFBoundaryType.Inside, None, False, make_paging()),
            point_list.RecordedValuesByCount(
                AFTime(t(1)), 2, True, AFBoundaryType.Inside, None, False, make_paging()
            ),
            point_list.InterpolatedValues(RANGE, ONE_HOUR, None, False, make_paging()),
            point_list.InterpolatedValuesByCount(RANGE, 2, None, False, make_paging()),
            point_list.InterpolatedValuesAtTimes(List([AFTime(t(1))]), None, False, make_paging()),
            point_list.PlotValues(RANGE, 2, make_paging()),
        ]
        for stream in calls:
            results = list(stream)
            assert names(results) == ["Broken", "A"]
            assert_error_values(results[0], "point is not available")
            assert all(value.IsGood for value in results[1])

    def test_point_error_is_raised_by_single_point_call(self) -> None:
        (broken,) = points("Broken")
        with pytest.raises(PIException, match="point is not available"):
            broken.InterpolatedValue(AFTime(t(1)))

    def test_invalid_arguments_affect_entire_call_eagerly(self) -> None:
        point_list = points("Broken", "A")
        with pytest.raises(ArgumentOutOfRangeException):
            point_list.RecordedValues(RANGE, AFBoundaryType.Inside, None, False, make_paging(), -1)
        with pytest.raises(ArgumentException):
            point_list.RecordedValuesByCount(
                AFTime(t(1)), 0, True, AFBoundaryType.Inside, None, False, make_paging()
            )
        with pytest.raises(ArgumentException):
            point_list.InterpolatedValues(RANGE, AFTimeSpan.Parse("0s"), None, False, make_paging())
        with pytest.raises(ArgumentException):
            point_list.InterpolatedValuesByCount(RANGE, 0, None, False, make_paging())
        with pytest.raises(ArgumentException):
            times = List([AFTime(t(1)), AFTime(t(3)), AFTime(t(2))])
            point_list.InterpolatedValuesAtTimes(times, None, False, make_paging())
        with pytest.raises(ArgumentNullException):
            point_list.InterpolatedValuesAtTimes(None, None, False, make_paging())
        with pytest.raises(ArgumentOutOfRangeException):
            point_list.PlotValues(RANGE, 0, make_paging())

    def test_paging_config_is_required(self) -> None:
        with pytest.raises(ArgumentNullException):
            points("A").RecordedValues(RANGE, AFBoundaryType.Inside, None, False, None)
        with pytest.raises(ArgumentNullException):
            points("A").RecordedValuesByCount(
                AFTime(t(1)), 1, True, AFBoundaryType.Inside, None, False, None
            )
        with pytest.raises(ArgumentNullException):
            points("A").InterpolatedValuesByCount(RANGE, 1, None, False, None)
        with pytest.raises(ArgumentNullException):
            points("A").PlotValues(RANGE, 2, None)

    def test_empty_list(self) -> None:
        assert (
            list(PIPointList().InterpolatedValues(RANGE, ONE_HOUR, None, False, make_paging()))
            == []
        )
        assert (
            list(
                PIPointList().RecordedValuesByCount(
                    AFTime(t(1)), 1, True, AFBoundaryType.Inside, None, False, make_paging()
                )
            )
            == []
        )
        assert (
            list(PIPointList().InterpolatedValuesByCount(RANGE, 2, None, False, make_paging()))
            == []
        )
        assert list(PIPointList().PlotValues(RANGE, 2, make_paging())) == []
        with pytest.raises(ArgumentOutOfRangeException):
            PIPointList().RecordedValues(
                RANGE, AFBoundaryType.Inside, None, False, make_paging(), -1
            )
        with pytest.raises(ArgumentException):
            PIPointList().RecordedValuesByCount(
                AFTime(t(1)), 0, True, AFBoundaryType.Inside, None, False, make_paging()
            )
        with pytest.raises(ArgumentException):
            PIPointList().InterpolatedValuesByCount(RANGE, 0, None, False, make_paging())
        with pytest.raises(ArgumentNullException):
            PIPointList().InterpolatedValuesAtTimes(None, None, False, make_paging())
        with pytest.raises(ArgumentOutOfRangeException):
            PIPointList().PlotValues(RANGE, 0, make_paging())

    def test_multiple_servers_are_not_supported(self) -> None:
        point_list = points("A")
        point_list.AddRange(PIPoint.FindPIPoints(PIServer("Other"), List(["C"])))
        with pytest.raises(FakeNotSupportedError):
            point_list.InterpolatedValues(RANGE, ONE_HOUR, None, False, make_paging())


class TestBulkLazyAndErrors:
    def test_bulk_methods_evaluate_lazily_and_only_once(self) -> None:
        reads: list[str] = []
        register_server(
            "Lazy",
            (
                FakePoint("A", events=(FakeEvent(t(1), 1.0), FakeEvent(t(2), 2.0))),
                FakePoint("B", events=(FakeEvent(t(1), 10.0),)),
                FakePoint("C", events=(FakeEvent(t(1), 100.0),)),
            ),
            on_point_read=reads.append,
        )
        plist = points("A", "B", "C", server="Lazy")

        stream = plist.RecordedValues(RANGE, AFBoundaryType.Inside, None, False, make_paging())
        assert reads == []
        it = iter(stream)
        assert reads == []
        first = next(it)
        assert first.PIPoint is not None and first.PIPoint.Name == "A"
        assert reads == ["A"]
        second = next(it)
        assert second.PIPoint is not None and second.PIPoint.Name == "B"
        assert reads == ["A", "B"]
        remaining = list(it)
        assert len(remaining) == 1 and reads == ["A", "B", "C"]
        with pytest.raises(InvalidOperationException):
            list(stream)

    def test_all_bulk_methods_are_one_shot(self) -> None:
        plist = points("A")
        streams: list[object] = [
            plist.RecordedValues(RANGE, AFBoundaryType.Inside, None, False, make_paging()),
            plist.RecordedValuesByCount(
                AFTime(t(1)), 1, True, AFBoundaryType.Inside, None, False, make_paging()
            ),
            plist.InterpolatedValues(RANGE, ONE_HOUR, None, False, make_paging()),
            plist.InterpolatedValuesByCount(RANGE, 2, None, False, make_paging()),
            plist.InterpolatedValuesAtTimes(List([AFTime(t(1))]), None, False, make_paging()),
            plist.PlotValues(RANGE, 2, make_paging()),
            plist.Summaries(
                RANGE,
                ONE_HOUR,
                AFSummaryTypes.Average,
                AFCalculationBasis.TimeWeighted,
                AFTimestampCalculation.Auto,
                make_paging(),
            ),
            plist.Summary(
                RANGE,
                AFSummaryTypes.Average,
                AFCalculationBasis.TimeWeighted,
                AFTimestampCalculation.Auto,
                make_paging(),
            ),
            PIPointList().RecordedValues(RANGE, AFBoundaryType.Inside, None, False, make_paging()),
        ]
        for stream in streams:
            assert isinstance(stream, object)
            list(stream)  # type: ignore[call-overload]
            with pytest.raises(InvalidOperationException):
                list(stream)  # type: ignore[call-overload]

    def test_arc_max_collect_wraps_only_exceeding_point_in_bulk_call(self) -> None:
        register_server(
            "Cap",
            (
                FakePoint(
                    "Dense",
                    events=(FakeEvent(t(1), 1.0), FakeEvent(t(2), 2.0), FakeEvent(t(3), 3.0)),
                ),
                FakePoint("Sparse", events=(FakeEvent(t(1), 10.0),)),
            ),
            arc_max_collect=2,
        )
        plist = points("Dense", "Sparse", server="Cap")
        full_range = AFTimeRange(AFTime(t(0)), AFTime(t(4)))

        with set_environment(now=t(10)):
            dense, sparse = list(
                plist.RecordedValues(full_range, AFBoundaryType.Inside, None, False, make_paging())
            )
            assert_error_values(dense, "[-11091] Event collection exceeded the maximum allowed.")
            assert [v.Value for v in sparse] == [10.0]

            # maxCount <= arc_max_collect なら Dense も成功する
            dense_ok, sparse_ok = list(
                plist.RecordedValues(
                    full_range, AFBoundaryType.Inside, None, False, make_paging(), 2
                )
            )
            assert [v.Value for v in dense_ok] == [1.0, 2.0]
            assert [v.Value for v in sparse_ok] == [10.0]

    def test_bulk_error_string_sets_paging_error_and_raises_operation_canceled(self) -> None:
        register_server(
            "Down",
            (FakePoint("A", events=(FakeEvent(t(1), 1.0),)),),
            bulk_error="[-10722] PINET: Timeout on PI RPC or System Call.",
        )
        plist = points("A", server="Down")
        paging = make_paging()

        # 呼び出し時点では例外にせず、反復開始時に OperationCanceledException を送出する
        stream = plist.RecordedValues(RANGE, AFBoundaryType.Inside, None, False, paging)
        assert paging.Error is None
        with pytest.raises(OperationCanceledException):
            next(iter(stream))
        assert isinstance(paging.Error, PIException)
        assert "-10722" in str(paging.Error)

    def test_bulk_error_aggregate_exception_is_preserved(self) -> None:
        inner1 = PIException("server timeout")
        inner2 = PIException("bulk queue full")
        agg = AggregateException([inner1, inner2])
        register_server(
            "DownAgg",
            (FakePoint("A", events=(FakeEvent(t(1), 1.0),)),),
            bulk_error=agg,
        )
        plist = points("A", server="DownAgg")
        paging = make_paging()
        stream = plist.Summaries(
            RANGE,
            ONE_HOUR,
            AFSummaryTypes.Average,
            AFCalculationBasis.TimeWeighted,
            AFTimestampCalculation.Auto,
            paging,
        )
        with pytest.raises(OperationCanceledException):
            list(stream)
        assert paging.Error is agg
        assert isinstance(paging.Error, AggregateException)
        assert paging.Error.InnerExceptions == (inner1, inner2)

    def test_bulk_error_resets_on_next_call_and_empty_list_does_not_fail(self) -> None:
        register_server(
            "FailOnce",
            (FakePoint("A", events=(FakeEvent(t(1), 1.0),)),),
            bulk_error="timeout",
        )
        paging = make_paging()
        # 空リストは RPC なしで終了し Error は None のまま
        assert (
            list(PIPointList().RecordedValues(RANGE, AFBoundaryType.Inside, None, False, paging))
            == []
        )
        assert paging.Error is None

        with pytest.raises(OperationCanceledException):
            list(
                points("A", server="FailOnce").RecordedValues(
                    RANGE, AFBoundaryType.Inside, None, False, paging
                )
            )
        assert paging.Error is not None

        # 同じ pagingConfig を正常サーバーで再呼び出しすると Error はリセットされる
        results = list(
            points("A", server="S").RecordedValues(
                RANGE, AFBoundaryType.Inside, None, False, paging
            )
        )
        assert len(results) == 1
        assert paging.Error is None


class TestBulkSummaries:
    TYPES = AFSummaryTypes.Average | AFSummaryTypes.Count

    def summaries(self, point_list: PIPointList) -> list[Dictionary[AFSummaryTypes, AFValues]]:
        return list(
            point_list.Summaries(
                RANGE,
                ONE_HOUR,
                self.TYPES,
                AFCalculationBasis.TimeWeighted,
                AFTimestampCalculation.Auto,
                make_paging(),
            )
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
                make_paging(),
            )

    def test_zero_duration_raises_eagerly(self) -> None:
        with pytest.raises(ArgumentException):
            points("A").Summaries(
                RANGE,
                AFTimeSpan.Parse("0s"),
                self.TYPES,
                AFCalculationBasis.TimeWeighted,
                AFTimestampCalculation.Auto,
                make_paging(),
            )


class TestBulkSummary:
    TYPES = AFSummaryTypes.Average | AFSummaryTypes.Count

    def summary(self, point_list: PIPointList) -> list[Dictionary[AFSummaryTypes, AFValue]]:
        return list(
            point_list.Summary(
                RANGE,
                self.TYPES,
                AFCalculationBasis.TimeWeighted,
                AFTimestampCalculation.Auto,
                make_paging(),
            )
        )

    def test_summary_matches_single_point_call_without_duplicates(self) -> None:
        results = self.summary(points("A", "B", "A"))
        assert len(results) == 2
        first = results[0]
        assert list(first.Keys) == [AFSummaryTypes.Average, AFSummaryTypes.Count]
        average = first[AFSummaryTypes.Average]
        assert average.PIPoint is not None and average.PIPoint.Name == "A"
        (a,) = points("A")
        expected = a.Summary(
            RANGE, self.TYPES, AFCalculationBasis.TimeWeighted, AFTimestampCalculation.Auto
        )
        for summary_type in (AFSummaryTypes.Average, AFSummaryTypes.Count):
            assert first[summary_type].Value == expected[summary_type].Value
            assert first[summary_type].Timestamp == expected[summary_type].Timestamp
        assert results[1][AFSummaryTypes.Average].Value == 10.0

    def test_point_error_is_wrapped_for_each_summary_type(self) -> None:
        broken, a = self.summary(points("Broken", "A"))
        assert list(broken.Keys) == [AFSummaryTypes.Average, AFSummaryTypes.Count]
        for value in broken.Values:
            assert isinstance(value.Value, PIException)
            assert str(value.Value) == "point is not available"
            assert value.Status == AFValueStatus.Bad
            assert value.PIPoint is not None and value.PIPoint.Name == "Broken"
        assert a[AFSummaryTypes.Count].IsGood

    def test_invalid_arguments_raise_eagerly(self) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            points("Broken").Summary(
                RANGE,
                getattr(AFSummaryTypes, "None"),
                AFCalculationBasis.TimeWeighted,
                AFTimestampCalculation.Auto,
                make_paging(),
            )
        with pytest.raises(ArgumentNullException):
            points("A").Summary(
                RANGE,
                self.TYPES,
                AFCalculationBasis.TimeWeighted,
                AFTimestampCalculation.Auto,
                None,
            )

    def test_lazy_evaluation_and_bulk_error(self) -> None:
        reads: list[str] = []
        register_server(
            "LazySummary",
            (
                FakePoint("A", events=(FakeEvent(t(1), 1.0),)),
                FakePoint("B", events=(FakeEvent(t(1), 2.0),)),
            ),
            on_point_read=reads.append,
        )
        stream = points("A", "B", server="LazySummary").Summary(
            RANGE,
            self.TYPES,
            AFCalculationBasis.TimeWeighted,
            AFTimestampCalculation.Auto,
            make_paging(),
        )
        assert reads == []
        iterator = iter(stream)
        next(iterator)
        assert reads[-1:] == ["A"]
        register_server("FailingSummary", (FakePoint("A"),), bulk_error="server is down")
        paging = make_paging()
        failing = points("A", server="FailingSummary").Summary(
            RANGE,
            self.TYPES,
            AFCalculationBasis.TimeWeighted,
            AFTimestampCalculation.Auto,
            paging,
        )
        with pytest.raises(OperationCanceledException):
            list(failing)
        assert isinstance(paging.Error, PIException)

    def test_empty_list(self) -> None:
        assert (
            list(
                PIPointList().Summary(
                    RANGE,
                    self.TYPES,
                    AFCalculationBasis.TimeWeighted,
                    AFTimestampCalculation.Auto,
                    make_paging(),
                )
            )
            == []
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
