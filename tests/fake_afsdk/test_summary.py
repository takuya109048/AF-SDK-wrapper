import math
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from afsdk_fake import set_environment
from afsdk_fake.exceptions import ArgumentException, ArgumentOutOfRangeException
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFEnumerationValue, AFValue, AFValues, AFValueStatus
from OSIsoft.AF.Data import AFCalculationBasis, AFSummaryTypes, AFTimestampCalculation
from OSIsoft.AF.PI import PIPoint, PIPointType, PIServer
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan
from System.Collections.Generic import List

S = AFSummaryTypes
TW = AFCalculationBasis.TimeWeighted
EW = AFCalculationBasis.EventWeighted
AUTO = AFTimestampCalculation.Auto
NO_DATA = AFEnumerationValue("No Data", 248)
CALC_FAILED = AFEnumerationValue("Calc Failed", 249)


def t(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 1, 1, hour, minute, tzinfo=UTC)


def time_range(start: datetime, end: datetime) -> AFTimeRange:
    return AFTimeRange(AFTime(start), AFTime(end))


FLOW = FakePoint(
    "Flow",
    PIPointType.Float64,
    events=(FakeEvent(t(1), 10.0), FakeEvent(t(2), 20.0), FakeEvent(t(4), 40.0)),
)
GAPPY = FakePoint(
    "Gappy",
    PIPointType.Float64,
    events=(
        FakeEvent(t(1), 10.0),
        FakeEvent.system_state(t(2), "I/O Timeout"),
        FakeEvent(t(3), 30.0),
    ),
)
VALVE = FakePoint("Valve", PIPointType.Int32, step=True, events=(FakeEvent(t(1), 1),))
STATE = FakePoint(
    "State", PIPointType.String, events=(FakeEvent(t(1), "RUN"), FakeEvent(t(2), "STOP"))
)


@pytest.fixture(autouse=True)
def _server() -> None:
    register_server("S", (FLOW, GAPPY, VALVE, STATE))


def point(name: str) -> PIPoint:
    (found,) = PIPoint.FindPIPoints(PIServer("S"), List([name]))
    return found


def summary(
    name: str,
    start: datetime,
    end: datetime,
    summary_type: AFSummaryTypes,
    basis: AFCalculationBasis = TW,
    time_type: AFTimestampCalculation = AUTO,
) -> dict[AFSummaryTypes, AFValue]:
    return point(name).Summary(time_range(start, end), summary_type, basis, time_type)


def summaries(
    name: str,
    start: datetime,
    end: datetime,
    duration: str,
    summary_type: AFSummaryTypes,
    basis: AFCalculationBasis = TW,
    time_type: AFTimestampCalculation = AUTO,
) -> dict[AFSummaryTypes, AFValues]:
    return point(name).Summaries(
        time_range(start, end), AFTimeSpan.Parse(duration), summary_type, basis, time_type
    )


def rows(values: AFValues) -> list[tuple[datetime, object]]:
    result = []
    for value in values:
        assert value.Timestamp is not None
        result.append((value.Timestamp.UtcTime, value.Value))
    return result


def stamp(value: AFValue) -> datetime:
    assert value.Timestamp is not None
    return value.Timestamp.UtcTime


def assert_bad(value: AFValue, state: AFEnumerationValue) -> None:
    assert (value.Value, value.Status) == (state, AFValueStatus.Bad)


class TestSummaryTimeWeighted:
    def test_linear(self) -> None:
        result = summary("Flow", t(1), t(3), S.All)
        # 1:00〜2:00 は 10→20、2:00〜3:00 は 20→30（4:00 の 40 へ向かう線形補間）
        expected = {
            S.Total: 20.0 * 7200 / 86400,
            S.Average: 20.0,
            S.Minimum: 10.0,
            S.Maximum: 30.0,
            S.Range: 20.0,
            S.StdDev: 20.0 / math.sqrt(12),
            S.PopulationStdDev: 20.0 / math.sqrt(12),
            S.Count: 7200.0,
            S.PercentGood: 100.0,
            S.TotalWithUOM: 20.0 * 7200 / 86400,
        }
        assert list(result.Keys) == list(expected)
        for summary_type, value in expected.items():
            assert result[summary_type].Value == pytest.approx(value), summary_type
            assert result[summary_type].Status == AFValueStatus.Good
            assert result[summary_type].PIPoint == point("Flow")

    def test_auto_timestamps(self) -> None:
        result = summary("Flow", t(1), t(3), S.Minimum | S.Maximum | S.Average)
        assert (stamp(result[S.Minimum]), stamp(result[S.Maximum])) == (t(1), t(3))
        assert stamp(result[S.Average]) == t(1)

    @pytest.mark.parametrize(
        ("time_type", "expected"),
        [
            (AFTimestampCalculation.EarliestTime, t(1)),
            (AFTimestampCalculation.MostRecentTime, t(3)),
        ],
    )
    def test_fixed_timestamps(self, time_type: AFTimestampCalculation, expected: datetime) -> None:
        result = summary("Flow", t(1), t(3), S.Maximum | S.Average, time_type=time_type)
        assert [stamp(value) for value in result.Values] == [expected, expected]

    def test_descending_range_uses_earlier_time_as_start(self) -> None:
        result = summary("Flow", t(3), t(1), S.Average | S.Maximum)
        assert result[S.Average].Value == pytest.approx(20.0)
        assert (stamp(result[S.Average]), stamp(result[S.Maximum])) == (t(1), t(3))

    @pytest.mark.parametrize(
        ("basis", "average", "maximum"),
        [
            (AFCalculationBasis.TimeWeightedDiscrete, 15.0, 20.0),
            (AFCalculationBasis.TimeWeightedContinuous, 20.0, 30.0),
        ],
    )
    def test_interpolation_override(
        self, basis: AFCalculationBasis, average: float, maximum: float
    ) -> None:
        result = summary("Flow", t(1), t(3), S.Average | S.Maximum, basis)
        assert result[S.Average].Value == pytest.approx(average)
        assert result[S.Maximum].Value == pytest.approx(maximum)

    def test_step_point_holds_value(self) -> None:
        result = summary("Valve", t(1), t(3), S.Average | S.Minimum)
        assert result[S.Average].Value == 1.0
        assert isinstance(result[S.Minimum].Value, float)

    def test_period_before_first_event_is_bad(self) -> None:
        result = summary("Flow", t(0), t(2), S.Average | S.Total | S.PercentGood | S.Count)
        assert result[S.Average].Value == pytest.approx(15.0)
        assert result[S.PercentGood].Value == pytest.approx(50.0)
        assert result[S.Count].Value == pytest.approx(3600.0)
        # Total は Good だった時間の割合で補正する（Average × 範囲の日数）
        assert result[S.Total].Value == pytest.approx(15.0 * 7200 / 86400)

    def test_bad_values_are_excluded(self) -> None:
        result = summary("Gappy", t(1), t(4), S.Average | S.PercentGood | S.Total | S.Minimum)
        # 1:00〜2:00 は 10 を保持（直後が Bad）、2:00〜3:00 は Bad、3:00〜4:00 は 30
        assert result[S.Average].Value == pytest.approx(20.0)
        assert result[S.PercentGood].Value == pytest.approx(200.0 / 3)
        assert result[S.Total].Value == pytest.approx(20.0 * 10800 / 86400)
        assert result[S.Minimum].Value == pytest.approx(10.0)

    def test_no_good_data(self) -> None:
        result = summary("Flow", t(0), t(1), S.Average | S.Count | S.PercentGood)
        assert_bad(result[S.Average], NO_DATA)
        assert stamp(result[S.Average]) == t(0)
        assert (result[S.Count].Value, result[S.PercentGood].Value) == (0.0, 0.0)


class TestSummaryEventWeighted:
    def test_statistics(self) -> None:
        result = summary("Flow", t(1), t(4), S.All, EW)
        mean = 70.0 / 3
        squares = sum((x - mean) ** 2 for x in (10.0, 20.0, 40.0))
        expected = {
            S.Total: 70.0,
            S.Average: mean,
            S.Minimum: 10.0,
            S.Maximum: 40.0,
            S.Range: 30.0,
            S.StdDev: math.sqrt(squares / 2),
            S.PopulationStdDev: math.sqrt(squares / 3),
            S.Count: 3.0,
            S.PercentGood: 100.0,
            S.TotalWithUOM: 70.0,
        }
        for summary_type, value in expected.items():
            assert result[summary_type].Value == pytest.approx(value), summary_type
        assert (stamp(result[S.Minimum]), stamp(result[S.Maximum])) == (t(1), t(4))

    def test_bad_events_are_excluded(self) -> None:
        result = summary("Gappy", t(1), t(3), S.Average | S.Count | S.PercentGood, EW)
        assert result[S.Average].Value == pytest.approx(20.0)
        assert result[S.Count].Value == 2.0
        assert result[S.PercentGood].Value == pytest.approx(200.0 / 3)

    def test_standard_deviation_needs_two_events(self) -> None:
        result = summary("Flow", t(0), t(1), S.StdDev | S.PopulationStdDev | S.Average, EW)
        assert_bad(result[S.StdDev], CALC_FAILED)
        assert_bad(result[S.PopulationStdDev], CALC_FAILED)
        assert result[S.Average].Value == 10.0

    def test_no_events(self) -> None:
        result = summary("Flow", t(5), t(6), S.Average | S.Count | S.PercentGood, EW)
        assert_bad(result[S.Average], NO_DATA)
        assert_bad(result[S.PercentGood], NO_DATA)
        assert result[S.Count].Value == 0.0


class TestSummaryArguments:
    def test_none_summary_type(self) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            summary("Flow", t(1), t(3), getattr(AFSummaryTypes, "None"))

    def test_non_numeric_point(self) -> None:
        result = summary("State", t(1), t(3), S.AllForNonNumeric | S.Average)
        assert list(result.Keys) == [S.Average, S.Count, S.PercentGood]
        assert_bad(result[S.Average], CALC_FAILED)
        assert result[S.Count].Value == pytest.approx(7200.0)
        assert result[S.PercentGood].Value == pytest.approx(100.0)

    def test_non_numeric_point_event_weighted(self) -> None:
        result = summary("State", t(1), t(3), S.AllForNonNumeric | S.Maximum, EW)
        assert_bad(result[S.Maximum], CALC_FAILED)
        assert (result[S.Count].Value, result[S.PercentGood].Value) == (2.0, 100.0)


class TestSummaries:
    def test_intervals(self) -> None:
        result = summaries("Flow", t(1), t(3, 30), "1h", S.Average | S.Maximum)
        # 3:00〜3:30 は 1 時間に満たないため返さない
        assert [(time, pytest.approx(v)) for time, v in rows(result[S.Average])] == [
            (t(1), 15.0),
            (t(2), 25.0),
        ]
        assert rows(result[S.Maximum]) == [(t(2), 20.0), (t(3), 30.0)]
        assert result[S.Average].PIPoint == point("Flow")

    @pytest.mark.parametrize(
        ("start", "end", "duration", "expected_starts"),
        [
            # Summaries のリファレンスの表と同じ組み合わせを 1 時間単位で縮小したもの
            (t(0), t(4, 30), "1h", [t(0), t(1), t(2), t(3)]),
            (t(4, 30), t(0), "1h", [t(3), t(2), t(1), t(0)]),
            (t(0), t(4, 30), "-1h", [t(0, 30), t(1, 30), t(2, 30), t(3, 30)]),
            (t(4, 30), t(0), "-1h", [t(3, 30), t(2, 30), t(1, 30), t(0, 30)]),
            (t(0), t(0, 30), "1h", []),
        ],
    )
    def test_interval_order(
        self, start: datetime, end: datetime, duration: str, expected_starts: list[datetime]
    ) -> None:
        result = summaries("Flow", start, end, duration, S.Count)
        assert [time for time, _ in rows(result[S.Count])] == expected_starts

    def test_most_recent_time(self) -> None:
        result = summaries(
            "Flow", t(1), t(3), "1h", S.Average, time_type=AFTimestampCalculation.MostRecentTime
        )
        assert [time for time, _ in rows(result[S.Average])] == [t(2), t(3)]

    @pytest.mark.parametrize(
        ("basis", "start", "end", "expected_counts"),
        [
            (EW, t(1), t(3), [1.0, 1.0]),  # 昇順: [1:00, 2:00), [2:00, 3:00)
            (EW, t(3), t(1), [0.0, 1.0]),  # 降順: (2:00, 3:00], (1:00, 2:00]
            (AFCalculationBasis.EventWeightedIncludeBothEnds, t(1), t(3), [2.0, 1.0]),
            (AFCalculationBasis.EventWeightedExcludeEarliestEvent, t(1), t(3), [1.0, 0.0]),
            (AFCalculationBasis.EventWeightedExcludeMostRecentEvent, t(1), t(3), [1.0, 1.0]),
            (EW, t(1), t(2), [2.0]),  # 区間が 1 つなら両端を含める
        ],
    )
    def test_event_weighted_boundaries(
        self,
        basis: AFCalculationBasis,
        start: datetime,
        end: datetime,
        expected_counts: list[float],
    ) -> None:
        result = summaries("Flow", start, end, "1h", S.Count, basis)
        assert [value for _, value in rows(result[S.Count])] == expected_counts

    def test_day_duration_follows_local_calendar(self) -> None:
        new_york = ZoneInfo("America/New_York")
        # 2026-03-08 に夏時間が始まり、その日は 23 時間
        start = datetime(2026, 3, 7, tzinfo=new_york)
        end = datetime(2026, 3, 9, tzinfo=new_york)
        with set_environment(timezone=new_york):
            result = point("Flow").Summaries(
                time_range(start, end), AFTimeSpan.Parse("1d"), S.Count, TW, AUTO
            )
        assert [value.Value for value in result[S.Count]] == [86400.0, 82800.0]

    def test_zero_duration(self) -> None:
        with pytest.raises(ArgumentException):
            summaries("Flow", t(1), t(3), "0s", S.Average)

    def test_none_summary_type(self) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            summaries("Flow", t(1), t(3), "1h", getattr(AFSummaryTypes, "None"))

    def test_failures_are_per_interval(self) -> None:
        result = summaries("Flow", t(0), t(2), "1h", S.Average)
        values = list(result[S.Average])
        assert_bad(values[0], NO_DATA)
        assert values[1].Value == pytest.approx(15.0)


def test_time_weighted_ignores_non_numeric_and_non_finite_good_values() -> None:
    mixed = FakePoint(
        "MixedNum",
        PIPointType.Float64,
        step=True,
        events=(
            FakeEvent(t(0), 10.0),
            FakeEvent(t(1), float("nan")),
            FakeEvent(t(2), "unexpected"),
            FakeEvent(t(3), float("inf")),
            FakeEvent(t(4), 30.0),
        ),
    )
    register_server("SumEdge", (mixed,))
    pt = PIPoint.FindPIPoints(PIServer("SumEdge"), List(["MixedNum"]))[0]
    res = pt.Summary(time_range(t(0), t(5)), S.All, TW, AUTO)
    # 5 時間すべて Good なので Count=18000s, PercentGood=100%、
    # ただし数値統計は 10.0（1h）と 30.0（1h）のみで計算され 0.0 が混入しない
    assert res[S.Count].Value == pytest.approx(5 * 3600.0)
    assert res[S.PercentGood].Value == pytest.approx(100.0)
    assert res[S.Average].Value == pytest.approx(20.0)
    assert res[S.Minimum].Value == pytest.approx(10.0)
    assert res[S.Maximum].Value == pytest.approx(30.0)
    assert res[S.StdDev].Value == pytest.approx(10.0)


def test_time_weighted_variance_avoids_catastrophic_cancellation() -> None:
    offset = 1e9
    shifted = FakePoint(
        "Shifted",
        PIPointType.Float64,
        step=True,
        events=(FakeEvent(t(0), offset + 1.0), FakeEvent(t(1), offset + 3.0)),
    )
    register_server("SumCancel", (shifted,))
    pt = PIPoint.FindPIPoints(PIServer("SumCancel"), List(["Shifted"]))[0]
    res = pt.Summary(time_range(t(0), t(2)), S.Average | S.StdDev, TW, AUTO)
    assert res[S.Average].Value == pytest.approx(offset + 2.0)
    assert res[S.StdDev].Value == pytest.approx(1.0, rel=1e-9)
