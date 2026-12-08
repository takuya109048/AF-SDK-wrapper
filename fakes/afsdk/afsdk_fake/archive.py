"""疑似 PI Data Archive の値取得ロジック（内挿、記録値）。

仕様は fakes/afsdk/README.md の「内挿」「リファレンスに基づく再現すべき挙動」と
「未確定の事項」の暫定仕様を参照。
"""

from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta

from OSIsoft.AF.Data import AFBoundaryType, AFRetrievalMode

from afsdk_fake.exceptions import ArgumentException, ArgumentOutOfRangeException
from afsdk_fake.model import FakeEvent, FakePoint

_NO_DATA_OFFSET = timedelta(seconds=1)


class Archive:
    """1 つの PI Point の記録値に対する読み取り操作。"""

    def __init__(self, point: FakePoint) -> None:
        self._point = point
        self._events = point.sorted_events()
        self._times = [event.timestamp for event in self._events]

    def _at_or_before(self, time: datetime) -> FakeEvent | None:
        index = bisect_right(self._times, time)
        return self._events[index - 1] if index > 0 else None

    def _after(self, time: datetime) -> FakeEvent | None:
        index = bisect_right(self._times, time)
        return self._events[index] if index < len(self._events) else None

    def _before(self, time: datetime) -> FakeEvent | None:
        index = bisect_left(self._times, time)
        return self._events[index - 1] if index > 0 else None

    def _has_event_at(self, time: datetime) -> bool:
        index = bisect_left(self._times, time)
        return index < len(self._times) and self._times[index] == time

    @property
    def is_numeric(self) -> bool:
        return self._point.is_numeric

    @property
    def effective_step(self) -> bool:
        return self._point.effective_step

    @property
    def events(self) -> tuple[FakeEvent, ...]:
        """時刻順の記録値。"""
        return self._events

    def _at_or_after(self, time: datetime) -> FakeEvent | None:
        index = bisect_left(self._times, time)
        return self._events[index] if index < len(self._events) else None

    def _exact(self, time: datetime) -> FakeEvent | None:
        index = bisect_left(self._times, time)
        if index < len(self._times) and self._times[index] == time:
            return self._events[index]
        return None

    def current_value(self, now: datetime) -> FakeEvent:
        """現在時刻以前の最新記録値。記録値がなければ now の No Data。"""
        found = self._at_or_before(now)
        return found if found is not None else FakeEvent.system_state(now, "No Data")

    def recorded_value(self, time: datetime, mode: AFRetrievalMode) -> FakeEvent:
        """AFRetrievalMode に従う単一記録値。該当しなければ指定時刻の No Data。"""
        if mode in (AFRetrievalMode.Auto, AFRetrievalMode.AtOrBefore):
            found = self._at_or_before(time)
        elif mode == AFRetrievalMode.Before:
            found = self._before(time)
        elif mode == AFRetrievalMode.AtOrAfter:
            found = self._at_or_after(time)
        elif mode == AFRetrievalMode.After:
            found = self._after(time)
        elif mode == AFRetrievalMode.Exact:
            found = self._exact(time)
        else:
            raise ArgumentException(f"unsupported AFRetrievalMode: {mode}")
        return found if found is not None else FakeEvent.system_state(time, "No Data")

    def interpolate(self, time: datetime, step: bool | None = None) -> FakeEvent:
        """指定時刻の内挿値。step を省略した場合は PI Point の Step 属性に従う。"""
        effective_step = self._point.effective_step if step is None else step
        return _between(time, self._at_or_before(time), self._after(time), effective_step)

    def left_limit(self, time: datetime, step: bool) -> FakeEvent:
        """指定時刻の直前までの値の変化を延長した値（時刻ちょうどの記録値は使わない）。

        時間重み付けサマリーで、区間の終端での値を求めるために使う。
        """
        return _between(time, self._before(time), self._at_or_after(time), step)

    def recorded(
        self,
        start: datetime,
        end: datetime,
        boundary: AFBoundaryType,
        max_count: int,
        now: datetime,
    ) -> list[FakeEvent]:
        """RecordedValues の結果。start > end の場合は時刻の降順。"""
        if max_count < 0:
            raise ArgumentOutOfRangeException("maxCount cannot be less than zero")
        low, high = min(start, end), max(start, end)
        result = [event for event in self._events if low <= event.timestamp <= high]
        latest = self._events[-1] if self._events else None
        spans_now = low <= now <= high and (latest is None or latest.timestamp < now)

        if boundary == AFBoundaryType.Outside:
            outer_before = None if self._has_event_at(low) else self._before(low)
            outer_after = None if self._has_event_at(high) else self._after(high)
            if outer_before is not None:
                result.insert(0, outer_before)
            if outer_after is not None:
                result.append(outer_after)
        elif boundary == AFBoundaryType.Interpolated:
            if not self._has_event_at(low):
                result.insert(0, self.interpolate(low))
            if not self._has_event_at(high) and not (spans_now and high > now):
                result.append(self.interpolate(high))

        if spans_now and boundary in (AFBoundaryType.Outside, AFBoundaryType.Interpolated):
            result.append(FakeEvent.system_state(now + _NO_DATA_OFFSET, "No Data"))

        result.sort(key=lambda event: event.timestamp)
        if start > end:
            result.reverse()
        return result[:max_count] if max_count > 0 else result

    def recorded_by_count(
        self,
        start: datetime,
        count: int,
        forward: bool,
        boundary: AFBoundaryType,
    ) -> list[FakeEvent]:
        """RecordedValuesByCount の結果。forward=False の場合は時刻の降順。"""
        if count <= 0:
            raise ArgumentException("count must be greater than zero")
        if forward:
            result = [event for event in self._events if event.timestamp >= start]
            if not self._has_event_at(start):
                if boundary == AFBoundaryType.Outside:
                    outer = self._before(start)
                    if outer is not None:
                        result.insert(0, outer)
                elif boundary == AFBoundaryType.Interpolated:
                    result.insert(0, self.interpolate(start))
        else:
            result = [event for event in reversed(self._events) if event.timestamp <= start]
            if not self._has_event_at(start):
                if boundary == AFBoundaryType.Outside:
                    outer = self._after(start)
                    if outer is not None:
                        result.insert(0, outer)
                elif boundary == AFBoundaryType.Interpolated:
                    result.insert(0, self.interpolate(start))
        return result[:count]


def _between(
    time: datetime, previous: FakeEvent | None, following: FakeEvent | None, step: bool
) -> FakeEvent:
    """前後の記録値から指定時刻の値を求める。"""
    if previous is None:
        return FakeEvent.system_state(time, "No Data")
    if previous.timestamp == time or not previous.is_good:
        return FakeEvent(time, previous.value, previous.status)
    start_value = _as_number(previous.value)
    end_value = None if following is None else _as_number(following.value)
    if (
        following is None
        or step
        or not following.is_good
        or start_value is None
        or end_value is None
    ):
        return FakeEvent(time, previous.value, previous.status)
    ratio = (time - previous.timestamp) / (following.timestamp - previous.timestamp)
    return FakeEvent(time, start_value + (end_value - start_value) * ratio, previous.status)


def _as_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)
