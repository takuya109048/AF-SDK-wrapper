"""疑似 OSIsoft.AF.Time 名前空間（AFTime, AFTimeSpan, AFTimeRange）。"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from afsdk_fake.environment import current_environment
from afsdk_fake.timeparse import (
    SpanParts,
    add_span,
    parse_span,
    parse_time,
    starts_relative,
    to_utc,
)

_EPOCH: datetime = datetime(1970, 1, 1, tzinfo=UTC)


class _StaticProperty[T]:
    """.NET の静的プロパティ（例: AFTime.Now）を再現する記述子。"""

    def __init__(self, getter: Callable[[], T]) -> None:
        self._getter = getter

    def __get__(self, instance: object, owner: type) -> T:
        return self._getter()


class AFTime:
    """時刻。内部では UTC の datetime（マイクロ秒精度）で保持する。

    コンストラクタは `str`（PI 時刻文字列）、`datetime`、
    `float`（1970-01-01 UTC からの秒数）を受け付ける。
    `int` は .NET の AFTime(Int64 ticks) と AFTime(Double seconds) を区別できないため受け付けない。
    """

    __slots__ = ("_utc",)

    def __init__(self, time: "str | datetime | float | AFTime") -> None:
        timezone = current_environment().timezone
        if isinstance(time, AFTime):
            self._utc: datetime = time._utc
        elif isinstance(time, str):
            self._utc = parse_time(time)
        elif isinstance(time, datetime):
            self._utc = to_utc(time, timezone)
        elif isinstance(time, float):
            self._utc = _EPOCH + timedelta(seconds=time)
        else:
            raise TypeError(f"unsupported AFTime argument type: {type(time).__name__}")

    Now: "_StaticProperty[AFTime]" = _StaticProperty(lambda: AFTime(current_environment().now))

    @staticmethod
    def Parse(input: str, provider: object | None = None) -> "AFTime":
        return AFTime(input)

    @property
    def UtcTime(self) -> datetime:
        return self._utc

    @property
    def LocalTime(self) -> datetime:
        return self._utc.astimezone(current_environment().timezone)

    @property
    def UtcSeconds(self) -> float:
        return (self._utc - _EPOCH).total_seconds()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, AFTime) and self._utc == other._utc

    def __hash__(self) -> int:
        return hash(self._utc)

    def __lt__(self, other: "AFTime") -> bool:
        return self._utc < other._utc

    def __le__(self, other: "AFTime") -> bool:
        return self._utc <= other._utc

    def __gt__(self, other: "AFTime") -> bool:
        return self._utc > other._utc

    def __ge__(self, other: "AFTime") -> bool:
        return self._utc >= other._utc

    def __repr__(self) -> str:
        return f"AFTime({self._utc.isoformat()!r})"

    def ToString(self) -> str:
        return self._utc.isoformat()


class AFTimeSpan:
    """時間間隔。年・月・日は現地時刻の暦で、時・分・秒・ミリ秒は経過時間で加算する。

    コンストラクタは `timedelta`（.NET の AFTimeSpan(TimeSpan)）、または
    年・月・日・時・分・秒・ミリ秒
    （.NET の AFTimeSpan(Int32, Int32, Int32, Double, Double, Double, Double)）を受け付ける。
    """

    __slots__ = ("_parts",)

    def __init__(
        self,
        years: int | timedelta = 0,
        months: int = 0,
        days: int = 0,
        hours: float = 0.0,
        minutes: float = 0.0,
        seconds: float = 0.0,
        milliseconds: float = 0.0,
    ) -> None:
        if isinstance(years, timedelta):
            self._parts: SpanParts = SpanParts(seconds=years.total_seconds())
        else:
            self._parts = SpanParts(
                years=years,
                months=months,
                days=days,
                hours=hours,
                minutes=minutes,
                seconds=seconds,
                milliseconds=milliseconds,
            )

    @staticmethod
    def _from_parts(parts: SpanParts) -> "AFTimeSpan":
        return AFTimeSpan(
            parts.years,
            parts.months,
            parts.days,
            parts.hours,
            parts.minutes,
            parts.seconds,
            parts.milliseconds,
        )

    Zero: "_StaticProperty[AFTimeSpan]" = _StaticProperty(lambda: AFTimeSpan())

    @staticmethod
    def Parse(input: str | None, provider: object | None = None) -> "AFTimeSpan":
        return AFTimeSpan._from_parts(parse_span(input))

    @property
    def Years(self) -> int:
        return self._parts.years

    @property
    def Months(self) -> int:
        return self._parts.months

    @property
    def Days(self) -> int:
        return self._parts.days

    @property
    def Hours(self) -> float:
        return self._parts.hours

    @property
    def Minutes(self) -> float:
        return self._parts.minutes

    @property
    def Seconds(self) -> float:
        return self._parts.seconds

    @property
    def Milliseconds(self) -> float:
        return self._parts.milliseconds

    @property
    def IsNegative(self) -> bool:
        reference = _EPOCH + timedelta(days=365 * 30)
        return add_span(reference, self._parts, current_environment().timezone) < reference

    def Add(self, time: AFTime) -> AFTime:
        return AFTime(add_span(time.UtcTime, self._parts, current_environment().timezone))

    def Negate(self) -> "AFTimeSpan":
        return AFTimeSpan._from_parts(self._parts.negate())

    def __eq__(self, other: object) -> bool:
        return isinstance(other, AFTimeSpan) and self._parts == other._parts

    def __hash__(self) -> int:
        return hash(self._parts)

    def __repr__(self) -> str:
        return f"AFTimeSpan({self._parts!r})"


class AFTimeRange:
    """開始時刻と終了時刻の組。開始時刻が終了時刻より後の場合は時刻の降順を表す。

    コンストラクタは `AFTime` の組、または PI 時刻文字列の組を受け付ける。
    文字列の相対指定はリファレンスの規則に従う（fakes/afsdk/README.md の「時刻文字列」）。
    """

    __slots__ = ("_start", "_end")

    def __init__(
        self,
        startTime: AFTime | str,
        endTime: AFTime | str,
        provider: object | None = None,
    ) -> None:
        if isinstance(startTime, AFTime) and isinstance(endTime, AFTime):
            self._start: AFTime = startTime
            self._end: AFTime = endTime
        elif isinstance(startTime, str) and isinstance(endTime, str):
            if starts_relative(startTime):
                end = parse_time(endTime)
                start = parse_time(startTime, reference=end)
            elif starts_relative(endTime):
                start = parse_time(startTime)
                end = parse_time(endTime, reference=start)
            else:
                start = parse_time(startTime)
                end = parse_time(endTime)
            self._start = AFTime(start)
            self._end = AFTime(end)
        else:
            raise TypeError("startTime and endTime must both be AFTime or both be str")

    @property
    def StartTime(self) -> AFTime:
        return self._start

    @property
    def EndTime(self) -> AFTime:
        return self._end

    @property
    def Span(self) -> timedelta:
        return self._end.UtcTime - self._start.UtcTime

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, AFTimeRange)
            and self._start == other._start
            and self._end == other._end
        )

    def __hash__(self) -> int:
        return hash((self._start, self._end))

    def __repr__(self) -> str:
        return f"AFTimeRange({self._start!r}, {self._end!r})"


__all__ = ["AFTime", "AFTimeRange", "AFTimeSpan"]
