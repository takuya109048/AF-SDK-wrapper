from datetime import UTC, datetime, timedelta

import pytest
from afsdk_fake import set_environment
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.PI import PIPointType

from afsdk_wrapper.adapters import (
    InvalidArgumentError,
    PointDataError,
    PointNotFoundError,
    ServerNotFoundError,
)
from afsdk_wrapper.adapters.client import PIClient
from afsdk_wrapper.core import (
    BoundaryType,
    CalculationBasis,
    DigitalState,
    PIValue,
    PointError,
    PointErrorKind,
    PointInfo,
    PointSummaries,
    PointType,
    PointValue,
    PointValues,
    Quality,
    RetrievalMode,
    SummaryType,
    TimestampCalculation,
)


def t(hour: int) -> datetime:
    return datetime(2026, 1, 1, hour, tzinfo=UTC)


NOW = datetime(2026, 1, 2, tzinfo=UTC)
FLOW = FakePoint(
    "Plant.Flow",
    PIPointType.Float64,
    point_source="R",
    events=(FakeEvent(t(1), 10.0), FakeEvent(t(2), 20.0), FakeEvent(t(4), 40.0)),
)
VALVE = FakePoint("Plant.Valve", PIPointType.Int32, step=True, events=(FakeEvent(t(1), 1),))
BROKEN = FakePoint("Plant.Broken", error="archive is offline")


@pytest.fixture
def client() -> PIClient:
    register_server("PIDA01", (FLOW, VALVE, BROKEN), default=True)
    register_server("PIDA02", ())
    return PIClient.connect()


def good(hour: int, value: object) -> PIValue:
    return PIValue(t(hour), value)  # type: ignore[arg-type]


class TestConnect:
    def test_default_and_named(self, client: PIClient) -> None:
        assert client.server_name == "PIDA01"
        assert PIClient.connect("pida02").server_name == "PIDA02"

    def test_missing_server(self, client: PIClient) -> None:
        with pytest.raises(ServerNotFoundError):
            PIClient.connect("missing")

    def test_no_default_server(self) -> None:
        with pytest.raises(ServerNotFoundError):
            PIClient.connect()

    def test_page_size_must_be_positive(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            PIClient.connect(page_size=0)


def test_find_points(client: PIClient) -> None:
    assert client.find_points("Plant.*", "R") == (
        PointInfo("Plant.Flow", PointType.FLOAT64, False),
    )
    assert [p.name for p in client.find_points("plant.v*")] == ["Plant.Valve"]


class TestRecordedValues:
    def test_single(self, client: PIClient) -> None:
        result = client.recorded_values("plant.flow", t(1), t(3))
        assert result == PointValues("Plant.Flow", (good(1, 10.0), good(2, 20.0)))

    def test_bulk_in_requested_order(self, client: PIClient) -> None:
        results = client.recorded_values(
            ["Plant.Valve", "Missing", "Plant.Broken", "Plant.Flow"], t(1), t(1)
        )
        assert results == (
            PointValues("Plant.Valve", (good(1, 1),)),
            PointError("Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing"),
            PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline"),
            PointValues("Plant.Flow", (good(1, 10.0),)),
        )

    def test_bad_values_are_kept(self, client: PIClient) -> None:
        with set_environment(now=NOW):
            result = client.recorded_values(
                "Plant.Flow", t(0), t(1), boundary=BoundaryType.INTERPOLATED
            )
        assert result.values[0] == PIValue(t(0), DigitalState("No Data", 248), Quality.BAD)

    def test_pi_time_strings(self, client: PIClient) -> None:
        with set_environment(now=t(3)):
            result = client.recorded_values("Plant.Flow", "*-2h", "*")
        assert [value.timestamp for value in result.values] == [t(1), t(2)]

    def test_max_count(self, client: PIClient) -> None:
        assert len(client.recorded_values("Plant.Flow", t(0), t(5), max_count=1).values) == 1
        with pytest.raises(InvalidArgumentError):
            client.recorded_values(["Plant.Flow"], t(0), t(5), max_count=-1)

    def test_single_errors(self, client: PIClient) -> None:
        with pytest.raises(PointNotFoundError):
            client.recorded_values("Missing", t(0), t(5))
        with pytest.raises(PointDataError, match="archive is offline"):
            client.recorded_values("Plant.Broken", t(0), t(5))

    def test_bulk_with_no_existing_points(self, client: PIClient) -> None:
        (result,) = client.recorded_values(["Missing"], t(0), t(5))
        assert isinstance(result, PointError) and result.kind == PointErrorKind.NOT_FOUND

    def test_naive_datetime(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            client.recorded_values("Plant.Flow", datetime(2026, 1, 1), t(5))

    def test_invalid_time_string(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            client.recorded_values("Plant.Flow", "not a time", "*")

    def test_by_count_single_and_bulk(self, client: PIClient) -> None:
        single = client.recorded_values_by_count("Plant.Flow", t(4), 2, forward=False)
        assert single == PointValues("Plant.Flow", (good(4, 40.0), good(2, 20.0)))

        bulk = client.recorded_values_by_count(
            ["Plant.Valve", "Missing", "Plant.Broken", "Plant.Flow"],
            t(1),
            2,
            boundary=BoundaryType.INTERPOLATED,
        )
        assert bulk == (
            PointValues("Plant.Valve", (good(1, 1),)),
            PointError("Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing"),
            PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline"),
            PointValues("Plant.Flow", (good(1, 10.0), good(2, 20.0))),
        )

    @pytest.mark.parametrize("count", [0, -1])
    def test_by_count_non_positive(self, client: PIClient, count: int) -> None:
        with pytest.raises(InvalidArgumentError):
            client.recorded_values_by_count("Plant.Flow", t(1), count)
        with pytest.raises(InvalidArgumentError):
            client.recorded_values_by_count(["Missing"], t(1), count)


class TestInterpolated:
    def test_interpolated_values(self, client: PIClient) -> None:
        for interval in ("1h", timedelta(hours=1)):
            result = client.interpolated_values("Plant.Flow", t(1), t(3), interval)
            assert [v.value for v in result.values] == [10.0, 20.0, 30.0]

    def test_bulk(self, client: PIClient) -> None:
        flow, valve = client.interpolated_values(["Plant.Flow", "Plant.Valve"], t(1), t(2), "1h")
        assert isinstance(flow, PointValues) and isinstance(valve, PointValues)
        assert [v.value for v in valve.values] == [1, 1]

    def test_zero_interval(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values(["Plant.Flow"], t(1), t(3), "0s")

    def test_by_count_single_and_bulk(self, client: PIClient) -> None:
        single = client.interpolated_values_by_count("Plant.Flow", t(1), t(4), 4)
        assert [v.value for v in single.values] == [10.0, 20.0, 30.0, 40.0]

        valve, missing, broken = client.interpolated_values_by_count(
            ["Plant.Valve", "Missing", "Plant.Broken"], t(1), t(3), 3
        )
        assert isinstance(valve, PointValues) and [v.value for v in valve.values] == [1, 1, 1]
        assert missing == PointError(
            "Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing"
        )
        assert broken == PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline")

    @pytest.mark.parametrize("count", [0, -1])
    def test_by_count_non_positive(self, client: PIClient, count: int) -> None:
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_by_count("Plant.Flow", t(1), t(4), count)
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_by_count(["Missing"], t(1), t(4), count)

    def test_at_times(self, client: PIClient) -> None:
        result = client.interpolated_values_at_times("Plant.Flow", [t(3), "2026-01-01T01:30:00Z"])
        assert [v.value for v in result.values] == [30.0, 15.0]
        (bulk,) = client.interpolated_values_at_times(["Plant.Flow"], [t(2)])
        assert isinstance(bulk, PointValues) and bulk.values == (good(2, 20.0),)

    def test_at_times_not_monotonic(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_at_times("Plant.Flow", [t(1), t(3), t(2)])


class TestSummaries:
    TYPES = frozenset({SummaryType.AVERAGE, SummaryType.MAXIMUM})

    def test_summaries(self, client: PIClient) -> None:
        result = client.summaries("Plant.Flow", t(1), t(3), "1h", self.TYPES)
        assert isinstance(result, PointSummaries)
        assert list(result.summaries) == [SummaryType.AVERAGE, SummaryType.MAXIMUM]
        assert [v.value for v in result.summaries[SummaryType.AVERAGE]] == [15.0, 25.0]
        assert [v.timestamp for v in result.summaries[SummaryType.MAXIMUM]] == [t(2), t(3)]

    def test_bulk_summaries(self, client: PIClient) -> None:
        broken, flow = client.summaries(
            ["Plant.Broken", "Plant.Flow"],
            t(1),
            t(3),
            timedelta(hours=1),
            {SummaryType.COUNT},
            CalculationBasis.EVENT_WEIGHTED,
            TimestampCalculation.MOST_RECENT_TIME,
        )
        assert broken == PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline")
        assert isinstance(flow, PointSummaries)
        assert [(v.timestamp, v.value) for v in flow.summaries[SummaryType.COUNT]] == [
            (t(2), 1.0),
            (t(3), 1.0),
        ]

    def test_summary(self, client: PIClient) -> None:
        result = client.summary("Plant.Flow", t(1), t(3), self.TYPES)
        assert result.summaries[SummaryType.AVERAGE] == (good(1, 20.0),)

    def test_bulk_summary(self, client: PIClient) -> None:
        results = client.summary(["Missing", "Plant.Broken", "Plant.Valve"], t(1), t(3), self.TYPES)
        missing, broken, valve = results
        assert isinstance(missing, PointError) and missing.kind == PointErrorKind.NOT_FOUND
        assert isinstance(broken, PointError) and broken.kind == PointErrorKind.DATA_ERROR
        assert isinstance(valve, PointSummaries)
        assert valve.summaries[SummaryType.MAXIMUM][0].value == 1.0

    def test_empty_summary_types(self, client: PIClient) -> None:
        with pytest.raises(InvalidArgumentError):
            client.summary("Plant.Flow", t(1), t(3), set())


class TestSingleValues:
    def test_current_value_single_and_bulk(self, client: PIClient) -> None:
        with set_environment(now=t(3)):
            assert client.current_value("plant.flow") == PointValue("Plant.Flow", good(2, 20.0))
            results = client.current_value(["Plant.Valve", "Missing", "Plant.Broken", "Plant.Flow"])
        assert results == (
            PointValue("Plant.Valve", good(1, 1)),
            PointError("Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing"),
            PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline"),
            PointValue("Plant.Flow", good(2, 20.0)),
        )

    def test_recorded_value_single_and_bulk(self, client: PIClient) -> None:
        assert client.recorded_value("Plant.Flow", t(2), RetrievalMode.BEFORE) == PointValue(
            "Plant.Flow", good(1, 10.0)
        )
        assert client.recorded_value("Plant.Flow", t(2), RetrievalMode.AFTER) == PointValue(
            "Plant.Flow", good(4, 40.0)
        )
        missing_exact = client.recorded_value("Plant.Flow", t(3), RetrievalMode.EXACT)
        assert missing_exact == PointValue(
            "Plant.Flow", PIValue(t(3), DigitalState("No Data", 248), Quality.BAD)
        )

        valve, broken, missing = client.recorded_value(
            ["Plant.Valve", "Plant.Broken", "Missing"], t(2), RetrievalMode.AT_OR_BEFORE
        )
        assert valve == PointValue("Plant.Valve", good(1, 1))
        assert broken == PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline")
        assert missing == PointError(
            "Missing", PointErrorKind.NOT_FOUND, "PI Point not found: Missing"
        )

    def test_interpolated_value_single_and_bulk(self, client: PIClient) -> None:
        assert client.interpolated_value("Plant.Flow", "2026-01-01T01:30:00Z") == PointValue(
            "Plant.Flow", PIValue(datetime(2026, 1, 1, 1, 30, tzinfo=UTC), 15.0)
        )
        flow, valve, broken = client.interpolated_value(
            ["Plant.Flow", "Plant.Valve", "Plant.Broken"], t(3)
        )
        assert flow == PointValue("Plant.Flow", good(3, 30.0))
        assert valve == PointValue("Plant.Valve", good(3, 1))
        assert broken == PointError("Plant.Broken", PointErrorKind.DATA_ERROR, "archive is offline")

    def test_single_value_errors(self, client: PIClient) -> None:
        with pytest.raises(PointNotFoundError):
            client.current_value("Missing")
        with pytest.raises(PointDataError, match="archive is offline"):
            client.current_value("Plant.Broken")
        with pytest.raises(InvalidArgumentError):
            client.recorded_value("Plant.Flow", datetime(2026, 1, 1))
        with pytest.raises(InvalidArgumentError):
            client.interpolated_value("Plant.Flow", "not a time")


FILTERED = DigitalState("Filtered", 244)


class TestFilterExpression:
    def test_recorded_values(self, client: PIClient) -> None:
        values = client.recorded_values(
            "Plant.Flow", t(0), t(5), filter_expression="'Plant.Flow' >= 20"
        )
        assert values.values == (good(2, 20.0), good(4, 40.0))

    def test_include_filtered(self, client: PIClient) -> None:
        values = client.recorded_values(
            "Plant.Flow",
            t(0),
            t(5),
            filter_expression="'Plant.Flow' >= 20",
            include_filtered=True,
        )
        assert values.values == (
            PIValue(t(1), FILTERED, Quality.BAD),
            good(2, 20.0),
            good(4, 40.0),
        )

    def test_recorded_values_by_count(self, client: PIClient) -> None:
        values = client.recorded_values_by_count(
            "Plant.Flow", t(0), 1, filter_expression="'Plant.Flow' > 30"
        )
        assert values.values == (good(4, 40.0),)

    def test_interpolated_values(self, client: PIClient) -> None:
        by_interval = client.interpolated_values(
            "Plant.Flow", t(1), t(3), "1h", filter_expression="'Plant.Flow' > 15"
        )
        assert by_interval.values == (good(2, 20.0), good(3, 30.0))
        by_count = client.interpolated_values_by_count(
            "Plant.Flow", t(1), t(3), 3, filter_expression="'Plant.Flow' < 25"
        )
        assert by_count.values == (good(1, 10.0), good(2, 20.0))
        at_times = client.interpolated_values_at_times(
            "Plant.Flow", [t(1), t(3)], filter_expression="'Plant.Flow' = 30"
        )
        assert at_times.values == (good(3, 30.0),)

    def test_none_and_empty_mean_no_filter(self, client: PIClient) -> None:
        unfiltered = client.recorded_values("Plant.Flow", t(0), t(5))
        for expression in (None, ""):
            values = client.recorded_values("Plant.Flow", t(0), t(5), filter_expression=expression)
            assert values == unfiltered

    def test_syntax_error_is_point_data_error(self, client: PIClient) -> None:
        with pytest.raises(PointDataError):
            client.recorded_values("Plant.Flow", t(0), t(5), filter_expression="'Plant.Flow' >")

    def test_bulk_applies_filter_and_wraps_syntax_errors(self, client: PIClient) -> None:
        (flow,) = client.interpolated_values(
            ["Plant.Flow"], t(1), t(3), "1h", filter_expression="'Plant.Flow' > 15"
        )
        assert isinstance(flow, PointValues)
        assert flow.values == (good(2, 20.0), good(3, 30.0))
        (broken,) = client.recorded_values(
            ["Plant.Flow"], t(0), t(5), filter_expression="('Plant.Flow' > 1"
        )
        assert isinstance(broken, PointError)
        assert broken.kind is PointErrorKind.DATA_ERROR


class TestEmptyAndMissingTagValidation:
    @pytest.mark.parametrize("tags", [[], ["Missing"]])
    def test_validates_arguments_even_when_no_points_found(
        self, client: PIClient, tags: list[str]
    ) -> None:
        with pytest.raises(InvalidArgumentError):
            client.recorded_values(tags, t(0), t(5), max_count=-1)
        with pytest.raises(InvalidArgumentError):
            client.recorded_values_columns(tags, t(0), t(5), max_count=-1)
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values(tags, t(0), t(5), timedelta(0))
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values(tags, t(0), t(5), "0s")
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_columns(tags, t(0), t(5), timedelta(0))
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_columns(tags, t(0), t(5), "0s")
        with pytest.raises(InvalidArgumentError):
            client.iter_interpolated_values_columns(tags, t(0), t(5), "0s")
        with pytest.raises(InvalidArgumentError):
            client.summaries(tags, t(0), t(5), timedelta(0), {SummaryType.AVERAGE})
        with pytest.raises(InvalidArgumentError):
            client.summaries(tags, t(0), t(5), "0s", {SummaryType.AVERAGE})
        with pytest.raises(InvalidArgumentError):
            client.summaries_columns(tags, t(0), t(5), timedelta(0), {SummaryType.AVERAGE})
        with pytest.raises(InvalidArgumentError):
            client.summaries_columns(tags, t(0), t(5), "0s", {SummaryType.AVERAGE})
        with pytest.raises(InvalidArgumentError):
            client.iter_summaries_columns(tags, t(0), t(5), "0s", {SummaryType.AVERAGE})
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_at_times(tags, [t(3), t(1), t(2)])
        with pytest.raises(InvalidArgumentError):
            client.interpolated_values_at_times_columns(tags, [t(3), t(1), t(2)])
        with pytest.raises(InvalidArgumentError):
            client.iter_interpolated_values_at_times_columns(tags, [t(3), t(1), t(2)])
