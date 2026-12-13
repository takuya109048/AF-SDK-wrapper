from datetime import UTC, datetime, timedelta

import pytest
from afsdk_fake.exceptions import FakeNotSupportedError
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFEnumerationValue, AFValues, AFValueStatus
from OSIsoft.AF.Data import AFBoundaryType
from OSIsoft.AF.PI import (
    PIException,
    PIPageType,
    PIPagingConfiguration,
    PIPoint,
    PIPointList,
    PIPointType,
    PIServer,
)
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan
from System.Collections.Generic import List

T0 = datetime(2025, 12, 31, tzinfo=UTC)
FILTERED = AFEnumerationValue("Filtered", 244)


def t(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


@pytest.fixture
def server() -> PIServer:
    flow = FakePoint(
        "Plant.Flow",
        PIPointType.Float64,
        events=(
            FakeEvent(t(0), 10.0),
            FakeEvent(t(1), 60.0),
            FakeEvent(t(2), 70.0),
            FakeEvent.system_state(t(3), "I/O Timeout"),
            FakeEvent(t(4), 20.0),
            FakeEvent(t(5), 80.0),
        ),
    )
    mode = FakePoint(
        "Line.Mode",
        PIPointType.String,
        events=(FakeEvent(t(0), "Auto"), FakeEvent(t(1), "Manual"), FakeEvent(t(2), "AUTO")),
    )
    count = FakePoint(
        "Line.Count", PIPointType.Int32, events=(FakeEvent(t(0), 6), FakeEvent(t(1), 5))
    )
    register_server("S", (flow, mode, count))
    return PIServer("S")


def point(server: PIServer, name: str) -> PIPoint:
    (found,) = PIPoint.FindPIPoints(server, List([name]))
    return found


def recorded(
    server: PIServer, expression: str | None, include: bool = False, name: str = "Plant.Flow"
) -> list[tuple[datetime, object]]:
    values = point(server, name).RecordedValues(
        AFTimeRange(AFTime(t(0)), AFTime(t(5))), AFBoundaryType.Inside, expression, include
    )
    return snapshot(values)


def snapshot(values: AFValues) -> list[tuple[datetime, object]]:
    return [(v.Timestamp.UtcTime, v.Value) for v in values if v.Timestamp is not None]


class TestExpressions:
    @pytest.mark.parametrize(
        ("expression", "expected_hours"),
        [
            (None, [0, 1, 2, 3, 4, 5]),
            ("", [0, 1, 2, 3, 4, 5]),
            ("  ", [0, 1, 2, 3, 4, 5]),
            ("'Plant.Flow' > 50", [1, 2, 5]),
            ("'plant.flow' >= 60", [1, 2, 5]),
            ("'Plant.Flow' <= 20", [0, 4]),
            ("'Plant.Flow' = 70", [2]),
            ("'Plant.Flow' <> 70", [0, 1, 4, 5]),  # 型が異なる比較は <> でも偽（暫定）
            ("'Plant.Flow' > 50 and 'Plant.Flow' < 75", [1, 2]),
            ("'Plant.Flow' < 15 or 'Plant.Flow' > 75", [0, 5]),
            ("not ('Plant.Flow' > 50)", [0, 3, 4]),
            ("'Plant.Flow' * 2 - 10 > 100", [1, 2, 5]),
            ("('Plant.Flow' + 10) / 2 = 35", [1]),
            ("-'Plant.Flow' < -65", [2, 5]),
            ("1.2e1 < 'Plant.Flow'", [1, 2, 4, 5]),
            ("'Plant.Flow' = \"I/O Timeout\"", [3]),
            ("1", [0, 1, 2, 3, 4, 5]),
            ("0", []),
        ],
    )
    def test_numeric_point(
        self, server: PIServer, expression: str | None, expected_hours: list[int]
    ) -> None:
        assert [time for time, _ in recorded(server, expression)] == [t(h) for h in expected_hours]

    def test_bad_values_do_not_pass_numeric_comparisons(self, server: PIServer) -> None:
        # デジタルステートと数値の比較は偽、算術はエラー値（暫定）
        assert t(3) not in [time for time, _ in recorded(server, "'Plant.Flow' < 1000")]
        assert t(3) not in [time for time, _ in recorded(server, "'Plant.Flow' + 0 <> 1")]

    def test_strings_compare_case_insensitively(self, server: PIServer) -> None:
        assert recorded(server, "'Line.Mode' = \"auto\"", name="Line.Mode") == [
            (t(0), "Auto"),
            (t(2), "AUTO"),
        ]
        assert recorded(server, "'Line.Mode' > 5", name="Line.Mode") == []

    def test_and_or_of_integers_are_bitwise(self, server: PIServer) -> None:
        # 6 and 2 = 2（真）、5 and 2 = 0（偽）。6 and 1 = 0（偽）、5 and 1 = 1（真）
        assert recorded(server, "'Line.Count' and 2", name="Line.Count") == [(t(0), 6)]
        assert recorded(server, "'Line.Count' and 1", name="Line.Count") == [(t(1), 5)]
        assert recorded(server, "'Line.Count' or 0", name="Line.Count") == [(t(0), 6), (t(1), 5)]

    def test_division_by_zero_is_filtered(self, server: PIServer) -> None:
        assert recorded(server, "'Plant.Flow' / 0 > 0") == []

    def test_bad_numeric_and_non_finite_and_not_fractional(self) -> None:
        bad_num = FakePoint(
            "Plant.Edge",
            PIPointType.Float64,
            events=(
                FakeEvent(t(0), 100.0, AFValueStatus.Bad),
                FakeEvent(t(1), 0.4, AFValueStatus.Good),
                FakeEvent(t(2), 0.0, AFValueStatus.Good),
                FakeEvent(t(3), float("nan"), AFValueStatus.Good),
                FakeEvent(t(4), float("inf"), AFValueStatus.Good),
                FakeEvent(t(5), 60.0, AFValueStatus.Good),
            ),
        )
        register_server("EdgeSrv", (bad_num,))
        srv = PIServer("EdgeSrv")
        # Bad 状態の数値イベントは数値比較を通らない
        assert recorded(srv, "'Plant.Edge' > 50", name="Plant.Edge") == [(t(5), 60.0)]
        # Not は 0 なら 1、それ以外は 0（0.4 は偽、NaN/inf はエラー値でクラッシュしない）
        assert recorded(srv, "not 'Plant.Edge'", name="Plant.Edge") == [(t(2), 0.0)]
        # NaN / inf / Bad は式の結果としても真扱いされない
        assert recorded(srv, "'Plant.Edge'", name="Plant.Edge") == [(t(1), 0.4), (t(5), 60.0)]
        assert recorded(srv, "'Plant.Edge' <> 1", name="Plant.Edge") == [
            (t(1), 0.4),
            (t(2), 0.0),
            (t(5), 60.0),
        ]
        # 算術オーバーフロー（inf 生成）も真にならない
        assert recorded(srv, "'Plant.Edge' * 1e308 * 10", name="Plant.Edge") == []

    def test_include_filtered_values(self, server: PIServer) -> None:
        assert recorded(server, "'Plant.Flow' > 50", include=True) == [
            (t(0), FILTERED),
            (t(1), 60.0),
            (t(2), 70.0),
            (t(3), FILTERED),
            (t(5), 80.0),
        ]
        values = point(server, "Plant.Flow").RecordedValues(
            AFTimeRange(AFTime(t(0)), AFTime(t(1))), AFBoundaryType.Inside, "0", True
        )
        assert [(v.Value, v.Status) for v in values] == [(FILTERED, AFValueStatus.Bad)]

    @pytest.mark.parametrize(
        "expression",
        [
            "TagVal('Plant.Flow') > 0",
            "'Plant.Flow' ^ 2 > 0",
            "'Plant.Flow' mod 2 = 0",
            "'Plant.Flow' in 1 .. 5",
            "if 'Plant.Flow' > 0 then 1 else 0",
            "'Other.Tag' > 0",
            "'*-1h' > 0",
        ],
    )
    def test_unsupported_syntax(self, server: PIServer, expression: str) -> None:
        with pytest.raises(FakeNotSupportedError):
            recorded(server, expression)

    @pytest.mark.parametrize(
        "expression", ["'Plant.Flow' >", "('Plant.Flow' > 1", "'Plant.Flow' > 1)", "> 1", "#"]
    )
    def test_syntax_errors_are_pi_exceptions(self, server: PIServer, expression: str) -> None:
        with pytest.raises(PIException):
            recorded(server, expression)


class TestMethods:
    def test_max_count_counts_after_filtering(self, server: PIServer) -> None:
        values = point(server, "Plant.Flow").RecordedValues(
            AFTimeRange(AFTime(t(0)), AFTime(t(5))),
            AFBoundaryType.Inside,
            "'Plant.Flow' > 50",
            False,
            2,
        )
        assert [time for time, _ in snapshot(values)] == [t(1), t(2)]

    def test_recorded_values_by_count_counts_after_filtering(self, server: PIServer) -> None:
        values = point(server, "Plant.Flow").RecordedValuesByCount(
            AFTime(t(0)), 2, True, AFBoundaryType.Inside, "'Plant.Flow' > 50", False
        )
        assert [time for time, _ in snapshot(values)] == [t(1), t(2)]
        backward = point(server, "Plant.Flow").RecordedValuesByCount(
            AFTime(t(5)), 3, False, AFBoundaryType.Inside, "'Plant.Flow' > 50", False
        )
        assert [time for time, _ in snapshot(backward)] == [t(5), t(2), t(1)]

    def test_interpolated_values_are_filtered(self, server: PIServer) -> None:
        flow = point(server, "Plant.Flow")
        span = AFTimeRange(AFTime(t(0)), AFTime(t(1)))
        values = flow.InterpolatedValues(span, AFTimeSpan.Parse("15m"), "'Plant.Flow' >= 35", True)
        assert snapshot(values) == [
            (t(0), FILTERED),
            (t(0.5), 35.0),
            (t(0.75), 47.5),
            (t(1), 60.0),
        ]
        by_count = flow.InterpolatedValuesByCount(span, 5, "'Plant.Flow' >= 35", False)
        assert [time for time, _ in snapshot(by_count)] == [t(0.5), t(0.75), t(1)]
        at_times = flow.InterpolatedValuesAtTimes(
            List([AFTime(t(0.5)), AFTime(t(1.5))]), "'Plant.Flow' < 50", False
        )
        assert snapshot(at_times) == [(t(0.5), 35.0)]

    def test_bulk_call_wraps_syntax_error_per_point(self, server: PIServer) -> None:
        points = PIPointList(PIPoint.FindPIPoints(server, List(["Plant.Flow"])))
        (result,) = points.RecordedValues(
            AFTimeRange(AFTime(t(0)), AFTime(t(5))),
            AFBoundaryType.Inside,
            "'Plant.Flow' >",
            False,
            PIPagingConfiguration(PIPageType.TagCount, 100),
        )
        (value,) = result
        assert isinstance(value.Value, PIException)
        assert not value.IsGood

    def test_bulk_call_filters_each_point(self, server: PIServer) -> None:
        points = PIPointList(PIPoint.FindPIPoints(server, List(["Plant.Flow"])))
        (result,) = points.InterpolatedValues(
            AFTimeRange(AFTime(t(0)), AFTime(t(2))),
            AFTimeSpan.Parse("1h"),
            "'Plant.Flow' > 50",
            False,
            PIPagingConfiguration(PIPageType.TagCount, 100),
        )
        assert [time for time, _ in snapshot(result)] == [t(1), t(2)]
