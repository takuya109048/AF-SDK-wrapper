"""疑似 PI Data Archive のサマリー計算（Summary / Summaries）。

仕様は fakes/afsdk/README.md の「サマリー」と「未確定の事項」の暫定仕様を参照。
"""

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from OSIsoft.AF.Data import AFCalculationBasis, AFSummaryTypes, AFTimestampCalculation

from afsdk_fake.archive import Archive
from afsdk_fake.exceptions import ArgumentOutOfRangeException
from afsdk_fake.model import FakeEvent

SUMMARY_TYPES: tuple[AFSummaryTypes, ...] = (
    AFSummaryTypes.Total,
    AFSummaryTypes.Average,
    AFSummaryTypes.Minimum,
    AFSummaryTypes.Maximum,
    AFSummaryTypes.Range,
    AFSummaryTypes.StdDev,
    AFSummaryTypes.PopulationStdDev,
    AFSummaryTypes.Count,
    AFSummaryTypes.PercentGood,
    AFSummaryTypes.TotalWithUOM,
)
"""結果の辞書のキーになる単独のサマリー種別（値の昇順）。"""

_NON_NUMERIC_TYPES: frozenset[AFSummaryTypes] = frozenset(
    {AFSummaryTypes.Count, AFSummaryTypes.PercentGood}
)
_SECONDS_PER_DAY = 86400.0
_EVENT_WEIGHTED: frozenset[AFCalculationBasis] = frozenset(
    {
        AFCalculationBasis.EventWeighted,
        AFCalculationBasis.EventWeightedExcludeMostRecentEvent,
        AFCalculationBasis.EventWeightedExcludeEarliestEvent,
        AFCalculationBasis.EventWeightedIncludeBothEnds,
    }
)


class Failure(Enum):
    """計算できなかった理由。結果の SYSTEM デジタルステートに対応する。"""

    NO_DATA = "No Data"
    CALC_FAILED = "Calc Failed"


@dataclass(frozen=True)
class Interval:
    """サマリーの区間。start < end（または等しい）で、結果の並びとは独立。"""

    start: datetime
    end: datetime


@dataclass(frozen=True)
class _Stat:
    """1 つのサマリー種別の計算結果。value が None なら failure が理由。"""

    value: float | None
    time: datetime | None = None
    failure: Failure = Failure.NO_DATA


def requested_types(summary_type: AFSummaryTypes) -> tuple[AFSummaryTypes, ...]:
    """フラグを単独のサマリー種別に分解する。None は ArgumentOutOfRangeException。"""
    types = tuple(member for member in SUMMARY_TYPES if summary_type & member)
    if not types:
        raise ArgumentOutOfRangeException("summaryType cannot be None")
    return types


def summarize(
    archive: Archive,
    interval: Interval,
    types: tuple[AFSummaryTypes, ...],
    basis: AFCalculationBasis,
    time_type: AFTimestampCalculation,
    single_interval: bool,
    descending: bool,
) -> dict[AFSummaryTypes, FakeEvent]:
    """1 つの区間のサマリー。キーは types の順。"""
    if basis in _EVENT_WEIGHTED:
        include_start, include_end = _event_boundaries(basis, single_interval, descending)
        stats = _event_weighted(archive, interval, include_start, include_end)
    else:
        stats = _time_weighted(archive, interval, _step_mode(archive, basis))
    numeric = archive.is_numeric
    result: dict[AFSummaryTypes, FakeEvent] = {}
    for summary_type in types:
        if not numeric and summary_type not in _NON_NUMERIC_TYPES:
            stat = _Stat(None, failure=Failure.CALC_FAILED)
        else:
            stat = stats[summary_type]
        result[summary_type] = _to_event(stat, summary_type, interval, time_type)
    return result


def _to_event(
    stat: _Stat,
    summary_type: AFSummaryTypes,
    interval: Interval,
    time_type: AFTimestampCalculation,
) -> FakeEvent:
    if time_type == AFTimestampCalculation.MostRecentTime:
        timestamp = interval.end
    elif (
        time_type == AFTimestampCalculation.Auto
        and summary_type in (AFSummaryTypes.Minimum, AFSummaryTypes.Maximum)
        and stat.time is not None
    ):
        timestamp = stat.time
    else:
        timestamp = interval.start
    if stat.value is None:
        return FakeEvent.system_state(timestamp, stat.failure.value)
    return FakeEvent(timestamp, stat.value)


def _step_mode(archive: Archive, basis: AFCalculationBasis) -> bool:
    if basis == AFCalculationBasis.TimeWeightedContinuous:
        return False
    if basis == AFCalculationBasis.TimeWeightedDiscrete:
        return True
    return archive.effective_step


def _event_boundaries(
    basis: AFCalculationBasis, single_interval: bool, descending: bool
) -> tuple[bool, bool]:
    """区間の開始時刻・終了時刻ちょうどのイベントを含めるか。"""
    if single_interval or basis == AFCalculationBasis.EventWeightedIncludeBothEnds:
        return True, True
    if basis == AFCalculationBasis.EventWeightedExcludeMostRecentEvent:
        return True, False
    if basis == AFCalculationBasis.EventWeightedExcludeEarliestEvent:
        return False, True
    return (False, True) if descending else (True, False)


def _time_weighted_stats(
    weighted: "list[tuple[float, float, datetime, float, datetime]]",
    good_seconds: float,
    total_seconds: float,
) -> dict[AFSummaryTypes, _Stat]:
    """時間重み付けの統計。

    weighted は有限数値かつ Good な区分ごとの (秒数, 始値, 始時刻, 終値, 終時刻)。
    """
    stats: dict[AFSummaryTypes, _Stat] = {
        AFSummaryTypes.Count: _Stat(good_seconds),
        AFSummaryTypes.PercentGood: _Stat(
            100.0 * good_seconds / total_seconds if total_seconds > 0 else 0.0
        ),
    }
    numeric_seconds = math.fsum(row[0] for row in weighted)
    if numeric_seconds <= 0:
        for summary_type in SUMMARY_TYPES:
            stats.setdefault(summary_type, _Stat(None))
        return stats
    integral = math.fsum(seconds * (v0 + v1) / 2.0 for seconds, v0, _, v1, _ in weighted)
    average = integral / numeric_seconds
    # 中心化積分 ∫(v(t) - μ)^2 dt により大きなオフセット値での桁落ちを防ぐ
    centered_sq = math.fsum(
        seconds
        * ((v0 - average) ** 2 + (v0 - average) * (v1 - average) + (v1 - average) ** 2)
        / 3.0
        for seconds, v0, _, v1, _ in weighted
    )
    variance = max(centered_sq / numeric_seconds, 0.0)
    candidates = [(v0, t0) for _, v0, t0, _, _ in weighted] + [
        (v1, t1) for _, _, _, v1, t1 in weighted
    ]
    minimum = min(candidates, key=lambda row: (row[0], row[1]))
    maximum = min(candidates, key=lambda row: (-row[0], row[1]))
    total = average * total_seconds / _SECONDS_PER_DAY
    stats.update(
        {
            AFSummaryTypes.Total: _Stat(total),
            AFSummaryTypes.TotalWithUOM: _Stat(total),
            AFSummaryTypes.Average: _Stat(average),
            AFSummaryTypes.Minimum: _Stat(minimum[0], minimum[1]),
            AFSummaryTypes.Maximum: _Stat(maximum[0], maximum[1]),
            AFSummaryTypes.Range: _Stat(maximum[0] - minimum[0]),
            AFSummaryTypes.StdDev: _Stat(math.sqrt(variance)),
            AFSummaryTypes.PopulationStdDev: _Stat(math.sqrt(variance)),
        }
    )
    return stats


def _time_weighted(archive: Archive, interval: Interval, step: bool) -> dict[AFSummaryTypes, _Stat]:
    """時間重み付けの統計。区間を記録値の時刻で区切り、区分ごとに値の変化を積分する。"""
    inner = [
        event.timestamp
        for event in archive.events
        if interval.start < event.timestamp < interval.end
    ]
    breakpoints = [interval.start, *sorted(set(inner)), interval.end]
    weighted: list[tuple[float, float, datetime, float, datetime]] = []
    good_durations: list[float] = []
    for begin, finish in zip(breakpoints, breakpoints[1:], strict=False):
        seconds = (finish - begin).total_seconds()
        if seconds <= 0:
            continue
        first = archive.interpolate(begin, step)
        if not first.is_good:
            continue
        good_durations.append(seconds)
        start_value = _as_float(first.value)
        if start_value is None:
            # 非数値・非有限の Good な値は Count / PercentGood にのみ計上し、数値統計には混ぜない
            continue
        last = archive.left_limit(finish, step)
        end_value = _as_float(last.value) if last.is_good else None
        weighted.append(
            (seconds, start_value, begin, start_value if end_value is None else end_value, finish)
        )
    total_seconds = (interval.end - interval.start).total_seconds()
    return _time_weighted_stats(weighted, math.fsum(good_durations), total_seconds)


def _event_weighted(
    archive: Archive, interval: Interval, include_start: bool, include_end: bool
) -> dict[AFSummaryTypes, _Stat]:
    """イベント重み付けの統計。区間内の記録値を等しく重み付けする。"""
    events = [
        event
        for event in archive.events
        if (
            interval.start < event.timestamp
            or (include_start and event.timestamp == interval.start)
        )
        and (event.timestamp < interval.end or (include_end and event.timestamp == interval.end))
    ]
    good = [event for event in events if event.is_good]
    values = [(_as_float(event.value), event.timestamp) for event in good]
    numbers = [(value, time) for value, time in values if value is not None]
    stats: dict[AFSummaryTypes, _Stat] = {
        AFSummaryTypes.Count: _Stat(float(len(good))),
        AFSummaryTypes.PercentGood: (
            _Stat(100.0 * len(good) / len(events)) if events else _Stat(None)
        ),
    }
    if not numbers:
        for summary_type in SUMMARY_TYPES:
            stats.setdefault(summary_type, _Stat(None))
        return stats
    count = len(numbers)
    total = math.fsum(value for value, _ in numbers)
    average = total / count
    squares = math.fsum((value - average) ** 2 for value, _ in numbers)
    minimum = min(numbers, key=lambda row: (row[0], row[1]))
    maximum = min(numbers, key=lambda row: (-row[0], row[1]))
    too_few = _Stat(None, failure=Failure.CALC_FAILED)
    stats.update(
        {
            AFSummaryTypes.Total: _Stat(total),
            AFSummaryTypes.TotalWithUOM: _Stat(total),
            AFSummaryTypes.Average: _Stat(average),
            AFSummaryTypes.Minimum: _Stat(minimum[0], minimum[1]),
            AFSummaryTypes.Maximum: _Stat(maximum[0], maximum[1]),
            AFSummaryTypes.Range: _Stat(maximum[0] - minimum[0]),
            AFSummaryTypes.StdDev: _Stat(math.sqrt(squares / (count - 1)))
            if count >= 2
            else too_few,
            AFSummaryTypes.PopulationStdDev: _Stat(math.sqrt(squares / count))
            if count >= 2
            else too_few,
        }
    )
    return stats


def _as_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    result = float(value)
    return result if math.isfinite(result) else None
