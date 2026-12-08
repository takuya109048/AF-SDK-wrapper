from datetime import UTC, datetime, timedelta

import pytest
from afsdk_fake import set_environment
from afsdk_fake.exceptions import ArgumentOutOfRangeException, FakeNotSupportedError
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFEnumerationValue, AFValues, AFValueStatus
from OSIsoft.AF.Data import AFBoundaryType
from OSIsoft.AF.PI import PIException, PIPoint, PIPointType, PIServer, PIServers
from OSIsoft.AF.Time import AFTime, AFTimeRange

NOW = datetime(2026, 1, 2, tzinfo=UTC)


def t(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 1, 1, hour, minute, tzinfo=UTC)


def time_range(start: datetime, end: datetime) -> AFTimeRange:
    return AFTimeRange(AFTime(start), AFTime(end))


def snapshot(values: AFValues) -> list[tuple[datetime, object, AFValueStatus]]:
    result = []
    for value in values:
        assert value.Timestamp is not None
        result.append((value.Timestamp.UtcTime, value.Value, value.Status))
    return result


GOOD = AFValueStatus.Good
BAD = AFValueStatus.Bad
NO_DATA = AFEnumerationValue("No Data", 248)

FLOW = FakePoint(
    "Plant.Flow",
    PIPointType.Float64,
    point_source="R",
    events=(FakeEvent(t(2), 20.0), FakeEvent(t(1), 10.0), FakeEvent(t(4), 40.0)),
)
VALVE = FakePoint(
    "Plant.Valve", PIPointType.Int32, step=True, point_source="L", events=(FakeEvent(t(1), 1),)
)
STATE = FakePoint("Line.State", PIPointType.String, events=(FakeEvent(t(1), "RUN"),))


@pytest.fixture
def server() -> PIServer:
    register_server("PIDA01", (FLOW, VALVE, STATE))
    register_server("PIDA02", (FakePoint("Other.Tag"),), default=True)
    return PIServer("PIDA01")


def find(server: PIServer, name: str) -> PIPoint:
    (point,) = PIPoint.FindPIPoints(server, [name])
    return point


class TestServers:
    def test_default_and_lookup(self, server: PIServer) -> None:
        servers = PIServers()
        assert servers.Count == 2 == len(servers)
        assert servers.DefaultPIServer == PIServer("PIDA02")
        assert servers["pida01"] == server
        assert servers["missing"] is None
        assert [s.Name for s in servers] == ["PIDA01", "PIDA02"]

    def test_default_is_first_registered_when_not_specified(self) -> None:
        register_server("A")
        register_server("B")
        assert PIServers().DefaultPIServer == PIServer("A")

    def test_no_servers(self) -> None:
        assert PIServers().DefaultPIServer is None


class TestFindPIPoints:
    @pytest.mark.parametrize(
        ("name_filter", "source_filter", "expected"),
        [
            ("Plant.*", None, ["Plant.Flow", "Plant.Valve"]),
            ("plant.*", None, ["Plant.Flow", "Plant.Valve"]),
            ("*", "R", ["Plant.Flow"]),
            ("Plant.F?ow", None, ["Plant.Flow"]),
            ("Plant.F", None, []),
            ("*.*", "?", ["Plant.Flow", "Plant.Valve"]),
        ],
    )
    def test_filter(
        self, server: PIServer, name_filter: str, source_filter: str | None, expected: list[str]
    ) -> None:
        points = PIPoint.FindPIPoints(server, name_filter, source_filter)
        assert [p.Name for p in points] == expected

    def test_regex_characters_are_literal(self, server: PIServer) -> None:
        assert PIPoint.FindPIPoints(server, "Plant.Flo[w]") == []

    def test_names_keep_order_and_skip_missing(self, server: PIServer) -> None:
        points = PIPoint.FindPIPoints(server, ["line.state", "missing", "Plant.Flow"])
        assert [p.Name for p in points] == ["Line.State", "Plant.Flow"]

    def test_point_properties(self, server: PIServer) -> None:
        flow, valve, state = (find(server, n) for n in ("Plant.Flow", "Plant.Valve", "Line.State"))
        assert (flow.PointType, flow.Step, flow.Server) == (PIPointType.Float64, False, server)
        assert valve.Step is True
        assert state.Step is True  # 非数値型は常に Step ON
        assert flow == find(server, "Plant.Flow")
        assert flow != valve

    def test_unknown_server(self, server: PIServer) -> None:
        with pytest.raises(PIException):
            PIPoint.FindPIPoints(PIServer("missing"), "*")


class TestRecordedValues:
    def recorded(
        self,
        server: PIServer,
        start: datetime,
        end: datetime,
        boundary: AFBoundaryType = AFBoundaryType.Inside,
        max_count: int = 0,
        name: str = "Plant.Flow",
    ) -> list[tuple[datetime, object, AFValueStatus]]:
        with set_environment(now=NOW):
            values = find(server, name).RecordedValues(
                time_range(start, end), boundary, None, False, max_count
            )
        return snapshot(values)

    def test_inside_ascending(self, server: PIServer) -> None:
        assert self.recorded(server, t(1), t(3)) == [(t(1), 10.0, GOOD), (t(2), 20.0, GOOD)]

    def test_descending_when_start_after_end(self, server: PIServer) -> None:
        assert self.recorded(server, t(3), t(1)) == [(t(2), 20.0, GOOD), (t(1), 10.0, GOOD)]

    def test_empty_range_returns_empty(self, server: PIServer) -> None:
        assert self.recorded(server, t(5), t(6)) == []

    def test_outside(self, server: PIServer) -> None:
        assert self.recorded(server, t(1, 30), t(3), AFBoundaryType.Outside) == [
            (t(1), 10.0, GOOD),
            (t(2), 20.0, GOOD),
            (t(4), 40.0, GOOD),
        ]

    def test_outside_does_not_add_when_event_on_boundary(self, server: PIServer) -> None:
        assert self.recorded(server, t(1), t(2), AFBoundaryType.Outside) == [
            (t(1), 10.0, GOOD),
            (t(2), 20.0, GOOD),
        ]

    def test_interpolated_linear(self, server: PIServer) -> None:
        assert self.recorded(server, t(1, 30), t(3), AFBoundaryType.Interpolated) == [
            (t(1, 30), 15.0, GOOD),
            (t(2), 20.0, GOOD),
            (t(3), 30.0, GOOD),
        ]

    def test_interpolated_step_holds_previous(self, server: PIServer) -> None:
        assert self.recorded(
            server, t(1, 30), t(3), AFBoundaryType.Interpolated, name="Plant.Valve"
        ) == [(t(1, 30), 1, GOOD), (t(3), 1, GOOD)]

    def test_interpolated_before_first_event_is_no_data(self, server: PIServer) -> None:
        assert self.recorded(server, t(0), t(1), AFBoundaryType.Interpolated) == [
            (t(0), NO_DATA, BAD),
            (t(1), 10.0, GOOD),
        ]

    @pytest.mark.parametrize(
        ("start", "end", "max_count", "expected_times"),
        [
            (t(0), t(5), 2, [t(1), t(2)]),
            (t(5), t(0), 2, [t(4), t(2)]),
            (t(0), t(5), 0, [t(1), t(2), t(4)]),
        ],
    )
    def test_max_count(
        self,
        server: PIServer,
        start: datetime,
        end: datetime,
        max_count: int,
        expected_times: list[datetime],
    ) -> None:
        result = self.recorded(server, start, end, max_count=max_count)
        assert [row[0] for row in result] == expected_times

    def test_negative_max_count(self, server: PIServer) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            self.recorded(server, t(0), t(5), max_count=-1)

    def test_filter_expression_is_not_supported(self, server: PIServer) -> None:
        with pytest.raises(FakeNotSupportedError):
            find(server, "Plant.Flow").RecordedValues(
                time_range(t(0), t(5)), AFBoundaryType.Inside, "'Plant.Flow' > 0", False
            )

    def test_no_data_after_current_time(self, server: PIServer) -> None:
        now = t(5)
        with set_environment(now=now):
            values = find(server, "Plant.Flow").RecordedValues(
                time_range(t(3), t(6)), AFBoundaryType.Interpolated, "", False
            )
        assert snapshot(values) == [
            (t(3), 30.0, GOOD),
            (t(4), 40.0, GOOD),
            (now + timedelta(seconds=1), NO_DATA, BAD),
        ]

    def test_inside_does_not_add_no_data(self, server: PIServer) -> None:
        with set_environment(now=t(5)):
            values = find(server, "Plant.Flow").RecordedValues(
                time_range(t(3), t(6)), AFBoundaryType.Inside, None, False
            )
        assert snapshot(values) == [(t(4), 40.0, GOOD)]

    def test_bad_previous_value_is_returned_as_is(self) -> None:
        point = FakePoint(
            "Bad.Tag",
            events=(
                FakeEvent(t(1), 1.0),
                FakeEvent.system_state(t(2), "I/O Timeout"),
                FakeEvent(t(3), 3.0),
            ),
        )
        register_server("S", (point,))
        with set_environment(now=NOW):
            values = find(PIServer("S"), "Bad.Tag").RecordedValues(
                time_range(t(2, 30), t(3)), AFBoundaryType.Interpolated, None, False
            )
        assert snapshot(values) == [
            (t(2, 30), AFEnumerationValue("I/O Timeout", 246), BAD),
            (t(3), 3.0, GOOD),
        ]

    def test_values_are_linked_to_point(self, server: PIServer) -> None:
        point = find(server, "Plant.Flow")
        with set_environment(now=NOW):
            values = point.RecordedValues(
                time_range(t(0), t(5)), AFBoundaryType.Inside, None, False
            )
        assert values.PIPoint == point
        assert all(value.PIPoint == point for value in values)
