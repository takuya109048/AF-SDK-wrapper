from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from afsdk_fake import set_environment
from afsdk_fake.exceptions import (
    ArgumentException,
    ArgumentNullException,
    ArgumentOutOfRangeException,
    FakeNotSupportedError,
)
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFEnumerationValue, AFValues, AFValueStatus
from OSIsoft.AF.Data import AFBoundaryType, AFRetrievalMode
from OSIsoft.AF.PI import PIException, PIPoint, PIPointType, PIServer, PIServers
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan
from System.Collections.Generic import List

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
    (point,) = PIPoint.FindPIPoints(server, List([name]))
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
        points = PIPoint.FindPIPoints(server, List(["line.state", "missing", "Plant.Flow"]))
        assert [p.Name for p in points] == ["Line.State", "Plant.Flow"]

    def test_names_with_wildcards_are_ignored(self, server: PIServer) -> None:
        points = PIPoint.FindPIPoints(server, List(["Plant.*", "Plant.Fl?w", "Plant.Valve"]))
        assert [p.Name for p in points] == ["Plant.Valve"]

    @pytest.mark.parametrize("name", ["Bad*Name", "Bad?Name", "Bad[1]", "Bad;Name", "Bad'Name"])
    def test_names_with_forbidden_characters_cannot_be_registered(self, name: str) -> None:
        with pytest.raises(ValueError, match="not allowed"):
            register_server("S", (FakePoint(name),))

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

    def test_unsupported_filter_syntax(self, server: PIServer) -> None:
        with pytest.raises(FakeNotSupportedError):
            find(server, "Plant.Flow").RecordedValues(
                time_range(t(0), t(5)), AFBoundaryType.Inside, "TagVal('Plant.Flow') > 0", False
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


class TestInterpolatedValue:
    @pytest.mark.parametrize(
        ("name", "time", "expected_value", "expected_status"),
        [
            ("Plant.Flow", t(1, 30), 15.0, GOOD),
            ("Plant.Flow", t(2), 20.0, GOOD),
            ("Plant.Flow", t(5), 40.0, GOOD),  # 最後の記録値より後は最新値
            ("Plant.Flow", t(0), NO_DATA, BAD),  # 最初の記録値より前
            ("Plant.Valve", t(3), 1, GOOD),
            ("Line.State", t(3), "RUN", GOOD),
        ],
    )
    def test_value_at_requested_time(
        self,
        server: PIServer,
        name: str,
        time: datetime,
        expected_value: object,
        expected_status: AFValueStatus,
    ) -> None:
        point = find(server, name)
        value = point.InterpolatedValue(AFTime(time))
        assert value.Timestamp == AFTime(time)
        assert (value.Value, value.Status) == (expected_value, expected_status)
        assert value.PIPoint == point


class TestInterpolatedValues:
    def interpolated(
        self, server: PIServer, start: datetime, end: datetime, interval: str
    ) -> list[tuple[datetime, object, AFValueStatus]]:
        values = find(server, "Plant.Flow").InterpolatedValues(
            time_range(start, end), AFTimeSpan.Parse(interval), None, False
        )
        return snapshot(values)

    def test_values(self, server: PIServer) -> None:
        assert self.interpolated(server, t(0), t(3), "1h") == [
            (t(0), NO_DATA, BAD),
            (t(1), 10.0, GOOD),
            (t(2), 20.0, GOOD),
            (t(3), 30.0, GOOD),
        ]

    @pytest.mark.parametrize(
        ("start", "end", "interval", "expected_times"),
        [
            # リファレンスの表（Y〜T を 5h 間隔）と同じ組み合わせを 1 時間単位で縮小したもの
            (t(0), t(4, 30), "1h", [t(0), t(1), t(2), t(3), t(4)]),
            (t(4, 30), t(0), "1h", [t(4), t(3), t(2), t(1), t(0)]),
            (t(0), t(4, 30), "-1h", [t(0, 30), t(1, 30), t(2, 30), t(3, 30), t(4, 30)]),
            (t(4, 30), t(0), "-1h", [t(4, 30), t(3, 30), t(2, 30), t(1, 30), t(0, 30)]),
            (t(1), t(1), "1h", [t(1)]),
        ],
    )
    def test_timestamps_and_order(
        self,
        server: PIServer,
        start: datetime,
        end: datetime,
        interval: str,
        expected_times: list[datetime],
    ) -> None:
        result = self.interpolated(server, start, end, interval)
        assert [row[0] for row in result] == expected_times

    def test_day_interval_follows_local_calendar(self) -> None:
        new_york = ZoneInfo("America/New_York")
        register_server("S", (FakePoint("Tag", events=(FakeEvent(t(0), 1.0),)),))
        point = find(PIServer("S"), "Tag")
        # 2026-03-08 に夏時間が始まる。1d は現地時刻の 0 時、24h は UTC で等間隔
        start = datetime(2026, 3, 7, tzinfo=new_york)
        end = datetime(2026, 3, 9, tzinfo=new_york)
        with set_environment(now=NOW, timezone=new_york):
            by_day = point.InterpolatedValues(
                time_range(start, end), AFTimeSpan.Parse("1d"), None, False
            )
            by_hours = point.InterpolatedValues(
                time_range(start, end), AFTimeSpan.Parse("24h"), None, False
            )
            day_times = [v.Timestamp.LocalTime for v in by_day if v.Timestamp is not None]
            hour_times = [v.Timestamp.LocalTime for v in by_hours if v.Timestamp is not None]
        assert [(x.day, x.hour) for x in day_times] == [(7, 0), (8, 0), (9, 0)]
        assert [(x.day, x.hour) for x in hour_times] == [(7, 0), (8, 0)]  # 3/9 1 時は範囲外

    def test_month_interval_from_month_end(self) -> None:
        register_server("S", (FakePoint("Tag", events=(FakeEvent(t(0), 1.0),)),))
        start = datetime(2026, 1, 31, tzinfo=UTC)
        end = datetime(2026, 4, 30, tzinfo=UTC)
        values = find(PIServer("S"), "Tag").InterpolatedValues(
            time_range(start, end), AFTimeSpan.Parse("1mo"), None, False
        )
        assert [row[0].date().isoformat() for row in snapshot(values)] == [
            "2026-01-31",
            "2026-02-28",
            "2026-03-28",
            "2026-04-28",
        ]

    @pytest.mark.parametrize("interval", ["0s", "1h-60m"])
    def test_interval_that_does_not_advance(self, server: PIServer, interval: str) -> None:
        with pytest.raises(ArgumentException):
            self.interpolated(server, t(0), t(3), interval)

    def test_unsupported_filter_syntax(self, server: PIServer) -> None:
        with pytest.raises(FakeNotSupportedError):
            find(server, "Plant.Flow").InterpolatedValues(
                time_range(t(0), t(3)), AFTimeSpan.Parse("1h"), "TagVal('Plant.Flow') > 0", False
            )

    def test_values_are_linked_to_point(self, server: PIServer) -> None:
        point = find(server, "Plant.Flow")
        values = point.InterpolatedValues(time_range(t(0), t(3)), AFTimeSpan.Parse("1h"), "", False)
        assert values.PIPoint == point
        assert all(value.PIPoint == point for value in values)


class TestInterpolatedValuesAtTimes:
    def at_times(
        self, server: PIServer, times: list[datetime]
    ) -> list[tuple[datetime, object, AFValueStatus]]:
        values = find(server, "Plant.Flow").InterpolatedValuesAtTimes(
            List(AFTime(time) for time in times), None, False
        )
        return snapshot(values)

    @pytest.mark.parametrize(
        "times",
        [
            [t(0), t(1, 30), t(3)],
            [t(3), t(1, 30), t(0)],
            [t(1, 30), t(1, 30)],
            [t(2)],
            [],
        ],
    )
    def test_values_in_given_order(self, server: PIServer, times: list[datetime]) -> None:
        expected = {t(0): (NO_DATA, BAD), t(1, 30): (15.0, GOOD), t(2): (20.0, GOOD)}
        expected[t(3)] = (30.0, GOOD)
        assert self.at_times(server, times) == [(time, *expected[time]) for time in times]

    def test_not_monotonic(self, server: PIServer) -> None:
        with pytest.raises(ArgumentException):
            self.at_times(server, [t(1), t(3), t(2)])

    def test_none(self, server: PIServer) -> None:
        with pytest.raises(ArgumentNullException):
            find(server, "Plant.Flow").InterpolatedValuesAtTimes(None, None, False)

    def test_unsupported_filter_syntax(self, server: PIServer) -> None:
        with pytest.raises(FakeNotSupportedError):
            find(server, "Plant.Flow").InterpolatedValuesAtTimes(List([AFTime(t(1))]), "x", False)


class TestRecordedValuesByCount:
    def by_count(
        self,
        server: PIServer,
        start: datetime,
        count: int,
        forward: bool = True,
        boundary: AFBoundaryType = AFBoundaryType.Inside,
    ) -> list[tuple[datetime, object, AFValueStatus]]:
        values = find(server, "Plant.Flow").RecordedValuesByCount(
            AFTime(start), count, forward, boundary, None, False
        )
        return snapshot(values)

    def test_forward_and_backward_inside(self, server: PIServer) -> None:
        assert self.by_count(server, t(1), 2, forward=True) == [
            (t(1), 10.0, GOOD),
            (t(2), 20.0, GOOD),
        ]
        assert self.by_count(server, t(4), 2, forward=False) == [
            (t(4), 40.0, GOOD),
            (t(2), 20.0, GOOD),
        ]
        assert self.by_count(server, t(5), 5, forward=True) == []
        assert self.by_count(server, t(0), 5, forward=False) == []

    def test_outside_and_interpolated_boundaries(self, server: PIServer) -> None:
        assert self.by_count(server, t(1, 30), 2, True, AFBoundaryType.Outside) == [
            (t(1), 10.0, GOOD),
            (t(2), 20.0, GOOD),
        ]
        assert self.by_count(server, t(1, 30), 2, False, AFBoundaryType.Outside) == [
            (t(2), 20.0, GOOD),
            (t(1), 10.0, GOOD),
        ]
        assert self.by_count(server, t(1, 30), 2, True, AFBoundaryType.Interpolated) == [
            (t(1, 30), 15.0, GOOD),
            (t(2), 20.0, GOOD),
        ]
        assert self.by_count(server, t(1, 30), 2, False, AFBoundaryType.Interpolated) == [
            (t(1, 30), 15.0, GOOD),
            (t(1), 10.0, GOOD),
        ]
        # 開始時刻ちょうどに記録値がある場合は外側の値・内挿値を追加しない
        assert self.by_count(server, t(2), 2, True, AFBoundaryType.Outside) == [
            (t(2), 20.0, GOOD),
            (t(4), 40.0, GOOD),
        ]
        assert self.by_count(server, t(2), 2, False, AFBoundaryType.Interpolated) == [
            (t(2), 20.0, GOOD),
            (t(1), 10.0, GOOD),
        ]

    @pytest.mark.parametrize("count", [0, -1])
    def test_non_positive_count_raises(self, server: PIServer, count: int) -> None:
        with pytest.raises(ArgumentException):
            self.by_count(server, t(1), count)

    def test_unsupported_filter_syntax(self, server: PIServer) -> None:
        with pytest.raises(FakeNotSupportedError):
            find(server, "Plant.Flow").RecordedValuesByCount(
                AFTime(t(1)), 2, True, AFBoundaryType.Inside, "TagVal('Plant.Flow') > 0", False
            )

    def test_values_are_linked_to_point(self, server: PIServer) -> None:
        point = find(server, "Plant.Flow")
        values = point.RecordedValuesByCount(
            AFTime(t(1)), 2, True, AFBoundaryType.Inside, "", False
        )
        assert values.PIPoint == point
        assert all(value.PIPoint == point for value in values)


class TestInterpolatedValuesByCount:
    def by_count(
        self, server: PIServer, start: datetime, end: datetime, count: int
    ) -> list[tuple[datetime, object, AFValueStatus]]:
        values = find(server, "Plant.Flow").InterpolatedValuesByCount(
            time_range(start, end), count, None, False
        )
        return snapshot(values)

    def test_evenly_spaced_ascending_and_descending(self, server: PIServer) -> None:
        assert self.by_count(server, t(1), t(4), 4) == [
            (t(1), 10.0, GOOD),
            (t(2), 20.0, GOOD),
            (t(3), 30.0, GOOD),
            (t(4), 40.0, GOOD),
        ]
        assert self.by_count(server, t(4), t(1), 4) == [
            (t(4), 40.0, GOOD),
            (t(3), 30.0, GOOD),
            (t(2), 20.0, GOOD),
            (t(1), 10.0, GOOD),
        ]

    def test_single_value_and_zero_span(self, server: PIServer) -> None:
        assert self.by_count(server, t(1, 30), t(4), 1) == [(t(1, 30), 15.0, GOOD)]
        assert self.by_count(server, t(2), t(2), 3) == [
            (t(2), 20.0, GOOD),
            (t(2), 20.0, GOOD),
            (t(2), 20.0, GOOD),
        ]

    @pytest.mark.parametrize("count", [0, -2])
    def test_non_positive_count_raises(self, server: PIServer, count: int) -> None:
        with pytest.raises(ArgumentException):
            self.by_count(server, t(1), t(4), count)

    def test_unsupported_filter_syntax(self, server: PIServer) -> None:
        with pytest.raises(FakeNotSupportedError):
            find(server, "Plant.Flow").InterpolatedValuesByCount(
                time_range(t(1), t(4)), 3, "TagVal('Plant.Flow') > 0", False
            )

    def test_values_are_linked_to_point(self, server: PIServer) -> None:
        point = find(server, "Plant.Flow")
        values = point.InterpolatedValuesByCount(time_range(t(1), t(2)), 2, "", False)
        assert values.PIPoint == point
        assert all(value.PIPoint == point for value in values)


class TestCurrentValue:
    def test_returns_latest_event_at_or_before_now(self, server: PIServer) -> None:
        point = find(server, "Plant.Flow")
        with set_environment(now=t(3)):
            value = point.CurrentValue()
        assert value.Timestamp == AFTime(t(2))
        assert (value.Value, value.Status) == (20.0, GOOD)
        assert value.PIPoint == point

    def test_no_data_when_no_event_before_now(self, server: PIServer) -> None:
        point = find(server, "Plant.Flow")
        with set_environment(now=t(0)):
            value = point.CurrentValue()
        assert value.Timestamp == AFTime(t(0))
        assert (value.Value, value.Status) == (NO_DATA, BAD)


class TestRecordedValue:
    def test_retrieval_mode_values_match_reference(self) -> None:
        assert [int(mode) for mode in AFRetrievalMode] == [0, 1, 2, 4, 6, 7]

    @pytest.mark.parametrize(
        ("time", "mode", "expected_time", "expected_value", "expected_status"),
        [
            (t(2), AFRetrievalMode.Auto, t(2), 20.0, GOOD),
            (t(2, 30), AFRetrievalMode.Auto, t(2), 20.0, GOOD),
            (t(2), AFRetrievalMode.AtOrBefore, t(2), 20.0, GOOD),
            (t(2, 30), AFRetrievalMode.AtOrBefore, t(2), 20.0, GOOD),
            (t(2), AFRetrievalMode.Before, t(1), 10.0, GOOD),
            (t(2, 30), AFRetrievalMode.Before, t(2), 20.0, GOOD),
            (t(2), AFRetrievalMode.AtOrAfter, t(2), 20.0, GOOD),
            (t(2, 30), AFRetrievalMode.AtOrAfter, t(4), 40.0, GOOD),
            (t(2), AFRetrievalMode.After, t(4), 40.0, GOOD),
            (t(2, 30), AFRetrievalMode.After, t(4), 40.0, GOOD),
            (t(2), AFRetrievalMode.Exact, t(2), 20.0, GOOD),
            (t(2, 30), AFRetrievalMode.Exact, t(2, 30), NO_DATA, BAD),
            (t(0), AFRetrievalMode.AtOrBefore, t(0), NO_DATA, BAD),
            (t(5), AFRetrievalMode.AtOrAfter, t(5), NO_DATA, BAD),
        ],
    )
    def test_modes(
        self,
        server: PIServer,
        time: datetime,
        mode: AFRetrievalMode,
        expected_time: datetime,
        expected_value: object,
        expected_status: AFValueStatus,
    ) -> None:
        point = find(server, "Plant.Flow")
        value = point.RecordedValue(AFTime(time), mode)
        assert value.Timestamp == AFTime(expected_time)
        assert (value.Value, value.Status) == (expected_value, expected_status)
        assert value.PIPoint == point


class TestArcMaxCollect:
    @pytest.mark.parametrize("limit", [0, -1, True])
    def test_register_server_rejects_invalid_arc_max_collect(self, limit: object) -> None:
        with pytest.raises(ValueError, match="arc_max_collect"):
            register_server("S", (), arc_max_collect=limit)  # type: ignore[arg-type]

    def test_register_server_rejects_invalid_bulk_error_type(self) -> None:
        with pytest.raises(TypeError, match="bulk_error"):
            register_server("S", (), bulk_error=123)  # type: ignore[arg-type]

    def test_recorded_values_limit_and_max_count_cap(self) -> None:
        register_server("Limited", (FLOW,), arc_max_collect=2)
        point = find(PIServer("Limited"), "Plant.Flow")
        with set_environment(now=NOW):
            # 3 件あるため maxCount=0（無制限）は [-11091] で失敗する
            with pytest.raises(PIException, match=r"-11091"):
                point.RecordedValues(time_range(t(0), t(5)), AFBoundaryType.Inside, None, False, 0)
            # maxCount > arc_max_collect かつ実件数 > arc_max_collect も失敗する
            with pytest.raises(PIException, match=r"-11091"):
                point.RecordedValues(time_range(t(0), t(5)), AFBoundaryType.Inside, None, False, 3)
            # maxCount <= arc_max_collect で件数を抑えれば成功する（境界値 = 2）
            capped = point.RecordedValues(
                time_range(t(0), t(5)), AFBoundaryType.Inside, None, False, 2
            )
            assert len(capped) == 2
            # フィルターで 2 件以下に絞られた場合も成功する
            filtered = point.RecordedValues(
                time_range(t(0), t(5)),
                AFBoundaryType.Inside,
                "'Plant.Flow' >= 20",
                False,
                0,
            )
            assert len(filtered) == 2

    def test_recorded_values_by_count_limit(self) -> None:
        register_server("Limited", (FLOW,), arc_max_collect=2)
        point = find(PIServer("Limited"), "Plant.Flow")
        assert (
            len(
                point.RecordedValuesByCount(
                    AFTime(t(1)), 2, True, AFBoundaryType.Inside, None, False
                )
            )
            == 2
        )
        with pytest.raises(PIException, match=r"-11091"):
            point.RecordedValuesByCount(AFTime(t(1)), 3, True, AFBoundaryType.Inside, None, False)

    def test_interpolated_methods_limit(self) -> None:
        register_server("Limited", (FLOW,), arc_max_collect=2)
        point = find(PIServer("Limited"), "Plant.Flow")
        assert (
            len(
                point.InterpolatedValues(
                    time_range(t(1), t(2)), AFTimeSpan.Parse("1h"), None, False
                )
            )
            == 2
        )
        with pytest.raises(PIException, match=r"-11091"):
            point.InterpolatedValues(time_range(t(1), t(3)), AFTimeSpan.Parse("1h"), None, False)

        assert len(point.InterpolatedValuesByCount(time_range(t(1), t(4)), 2, None, False)) == 2
        with pytest.raises(PIException, match=r"-11091"):
            point.InterpolatedValuesByCount(time_range(t(1), t(4)), 3, None, False)

        assert (
            len(point.InterpolatedValuesAtTimes(List([AFTime(t(1)), AFTime(t(2))]), None, False))
            == 2
        )
        with pytest.raises(PIException, match=r"-11091"):
            point.InterpolatedValuesAtTimes(
                List([AFTime(t(1)), AFTime(t(2)), AFTime(t(3))]), None, False
            )

    def test_on_point_read_callback(self) -> None:
        reads: list[str] = []
        broken = FakePoint("Broken", error="bad tag")
        register_server("Watched", (FLOW, broken), on_point_read=reads.append)
        srv = PIServer("Watched")
        find(srv, "Plant.Flow").CurrentValue()
        with pytest.raises(PIException):
            find(srv, "Broken").CurrentValue()
        assert reads == ["Plant.Flow", "Broken"]


class TestPlotValues:
    def test_selects_up_to_five_unique_significant_points_per_interval(self) -> None:
        # 1 区間に 8 点（先頭 50, 中間 40, 最小 10, 最大 90, Bad1, Bad2, 中間 60, 末尾 55）
        point_def = FakePoint(
            "Plant.Trend",
            PIPointType.Float64,
            events=(
                FakeEvent(t(0, 0), 50.0),
                FakeEvent(t(0, 5), 40.0),
                FakeEvent(t(0, 10), 10.0),
                FakeEvent(t(0, 20), 90.0),
                FakeEvent.system_state(t(0, 25), "I/O Timeout"),
                FakeEvent.system_state(t(0, 30), "Shutdown"),
                FakeEvent(t(0, 40), 60.0),
                FakeEvent(t(0, 55), 55.0),
            ),
        )
        register_server("PlotSrv", (point_def,))
        point = find(PIServer("PlotSrv"), "Plant.Trend")

        values = point.PlotValues(time_range(t(0), t(1)), 1)
        assert values.PIPoint == point
        assert all(v.PIPoint == point for v in values)
        assert snapshot(values) == [
            (t(0, 0), 50.0, GOOD),
            (t(0, 10), 10.0, GOOD),
            (t(0, 20), 90.0, GOOD),
            (t(0, 25), AFEnumerationValue("I/O Timeout", 246), BAD),
            (t(0, 55), 55.0, GOOD),
        ]

        # 降順では逆順になる
        desc = point.PlotValues(time_range(t(1), t(0)), 1)
        assert snapshot(desc) == list(reversed(snapshot(values)))

    def test_multiple_intervals_partition_without_overlap_and_deduplicate(self) -> None:
        # 3 区間 [0:00, 1:00), [1:00, 2:00), [2:00, 3:00]
        # 区間 0: 単調増加 3 点 → 先頭・末尾の 2 点に縮約
        # 区間 1: イベントなし → 0 点
        # 区間 2: 境界 2:00 と終端 3:00 を含む
        point_def = FakePoint(
            "Plant.Multi",
            PIPointType.Float64,
            events=(
                FakeEvent(t(0, 0), 1.0),
                FakeEvent(t(0, 20), 2.0),
                FakeEvent(t(0, 40), 3.0),
                FakeEvent(t(2, 0), 10.0),
                FakeEvent(t(2, 30), 5.0),
                FakeEvent(t(3, 0), 20.0),
            ),
        )
        register_server("PlotMulti", (point_def,))
        point = find(PIServer("PlotMulti"), "Plant.Multi")

        assert snapshot(point.PlotValues(time_range(t(0), t(3)), 3)) == [
            (t(0, 0), 1.0, GOOD),
            (t(0, 40), 3.0, GOOD),
            (t(2, 0), 10.0, GOOD),
            (t(2, 30), 5.0, GOOD),
            (t(3, 0), 20.0, GOOD),
        ]

        # 非常に大きい intervals でもイベント数 O(N) で高速に動作する
        assert len(point.PlotValues(time_range(t(0), t(3)), 1_000_000)) == 6

    def test_empty_zero_width_and_non_numeric_points(self) -> None:
        text_point = FakePoint(
            "Plant.Note",
            PIPointType.String,
            events=(
                FakeEvent(t(1, 0), "start"),
                FakeEvent(t(1, 10), "mid"),
                FakeEvent.system_state(t(1, 20), "No Data"),
                FakeEvent(t(1, 30), "end"),
            ),
        )
        digital_point = FakePoint(
            "Plant.Mode",
            PIPointType.Digital,
            events=(
                FakeEvent(t(1, 0), AFEnumerationValue("OFF", 0)),
                FakeEvent(t(1, 10), AFEnumerationValue("ON", 1)),
                FakeEvent.system_state(t(1, 20), "Bad Input"),
                FakeEvent(t(1, 30), AFEnumerationValue("AUTO", 2)),
            ),
        )
        register_server("PlotNonNum", (text_point, digital_point))
        srv = PIServer("PlotNonNum")

        note = find(srv, "Plant.Note")
        assert snapshot(note.PlotValues(time_range(t(0), t(0, 30)), 5)) == []
        assert snapshot(note.PlotValues(time_range(t(1, 0), t(1, 0)), 5)) == [
            (t(1, 0), "start", GOOD)
        ]
        assert snapshot(note.PlotValues(time_range(t(1, 0), t(2, 0)), 1)) == [
            (t(1, 0), "start", GOOD),
            (t(1, 20), NO_DATA, BAD),
            (t(1, 30), "end", GOOD),
        ]

        mode = find(srv, "Plant.Mode")
        assert snapshot(mode.PlotValues(time_range(t(1, 0), t(2, 0)), 1)) == [
            (t(1, 0), AFEnumerationValue("OFF", 0), GOOD),
            (t(1, 20), AFEnumerationValue("Bad Input", 255), BAD),
            (t(1, 30), AFEnumerationValue("AUTO", 2), GOOD),
        ]

    @pytest.mark.parametrize("intervals", [0, -1, -100])
    def test_non_positive_intervals_raises_argument_out_of_range(
        self, server: PIServer, intervals: int
    ) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            find(server, "Plant.Flow").PlotValues(time_range(t(0), t(5)), intervals)

    def test_invalid_intervals_type_raises_type_error(self, server: PIServer) -> None:
        with pytest.raises(TypeError):
            find(server, "Plant.Flow").PlotValues(time_range(t(0), t(5)), True)
        with pytest.raises(TypeError):
            find(server, "Plant.Flow").PlotValues(time_range(t(0), t(5)), 2.5)  # type: ignore[arg-type]

    def test_arc_max_collect_applies_to_plot_values(self) -> None:
        register_server("PlotCap", (FLOW,), arc_max_collect=2)
        point = find(PIServer("PlotCap"), "Plant.Flow")
        # 1 区間では単調増加 3 点が先頭・末尾の 2 点に縮約されるため上限 2 以内で成功
        assert len(point.PlotValues(time_range(t(0), t(5)), 1)) == 2
        # 5 区間では 3 点返るため ArcMaxCollect [-11091] で失敗
        with pytest.raises(PIException, match=r"-11091"):
            point.PlotValues(time_range(t(0), t(5)), 5)

    def test_plot_values_ignores_infinite_floats_for_min_max(self) -> None:
        inf_point = FakePoint(
            "Plant.Inf",
            PIPointType.Float64,
            events=(
                FakeEvent(t(0, 0), 10.0),
                FakeEvent(t(0, 10), float("inf")),
                FakeEvent(t(0, 20), 50.0),
                FakeEvent(t(0, 30), float("-inf")),
                FakeEvent(t(0, 40), 5.0),
                FakeEvent(t(0, 50), 20.0),
            ),
        )
        register_server("PlotInf", (inf_point,))
        pt = find(PIServer("PlotInf"), "Plant.Inf")
        got = snapshot(pt.PlotValues(time_range(t(0, 0), t(1, 0)), 1))
        assert got == [
            (t(0, 0), 10.0, GOOD),
            (t(0, 20), 50.0, GOOD),
            (t(0, 40), 5.0, GOOD),
            (t(0, 50), 20.0, GOOD),
        ]


def test_zero_width_recorded_values_interpolated_returns_single_event(server: PIServer) -> None:
    point = find(server, "Plant.Flow")
    values = point.RecordedValues(
        time_range(t(1, 30), t(1, 30)), AFBoundaryType.Interpolated, None, False
    )
    assert snapshot(values) == [(t(1, 30), 15.0, GOOD)]


def test_fake_indexers_reject_negative_and_bool_keys(server: PIServer) -> None:
    servers = PIServers()
    with pytest.raises(ArgumentOutOfRangeException):
        _ = servers[-1]
    with pytest.raises(TypeError):
        _ = servers[True]

    point = find(server, "Plant.Flow")
    values = point.RecordedValues(time_range(t(1), t(3)), AFBoundaryType.Inside, None, False)
    with pytest.raises(ArgumentOutOfRangeException):
        _ = values[-1]
    with pytest.raises(TypeError):
        _ = values[False]

    from OSIsoft.AF.PI import PIPointList

    plist = PIPointList(List([point]))
    with pytest.raises(ArgumentOutOfRangeException):
        _ = plist[-1]
    with pytest.raises(TypeError):
        _ = plist[True]
    with pytest.raises(ArgumentOutOfRangeException):
        plist[-1] = point
    with pytest.raises(TypeError):
        plist[False] = point

    results = plist.CurrentValue()
    with pytest.raises(ArgumentOutOfRangeException):
        _ = results[-1]
    with pytest.raises(TypeError):
        _ = results[True]
