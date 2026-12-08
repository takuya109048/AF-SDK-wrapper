"""PI 時刻文字列の解析と時刻演算（疑似 AF SDK の内部実装）。

対応範囲は fakes/afsdk/README.md の「時刻文字列」を参照。
"""

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

from afsdk_fake.environment import current_environment
from afsdk_fake.exceptions import FormatException


@dataclass(frozen=True)
class SpanParts:
    """時間間隔の構成要素。暦の要素（年・月・日）と固定長の要素を分けて保持する。"""

    years: int = 0
    months: int = 0
    days: int = 0
    hours: float = 0.0
    minutes: float = 0.0
    seconds: float = 0.0
    milliseconds: float = 0.0

    def negate(self) -> "SpanParts":
        return SpanParts(
            years=-self.years,
            months=-self.months,
            days=-self.days,
            hours=-self.hours,
            minutes=-self.minutes,
            seconds=-self.seconds,
            milliseconds=-self.milliseconds,
        )

    def fixed_delta(self) -> timedelta:
        """固定長の要素（時・分・秒・ミリ秒）の合計。"""
        return timedelta(
            hours=self.hours,
            minutes=self.minutes,
            seconds=self.seconds,
            milliseconds=self.milliseconds,
        )

    def is_zero(self) -> bool:
        return self == SpanParts()


_UNITS: dict[str, str] = {
    "ms": "milliseconds",
    "millisecond": "milliseconds",
    "milliseconds": "milliseconds",
    "s": "seconds",
    "second": "seconds",
    "seconds": "seconds",
    "m": "minutes",
    "minute": "minutes",
    "minutes": "minutes",
    "h": "hours",
    "hour": "hours",
    "hours": "hours",
    "d": "days",
    "day": "days",
    "days": "days",
    "w": "weeks",
    "week": "weeks",
    "weeks": "weeks",
    "mo": "months",
    "month": "months",
    "months": "months",
    "y": "years",
    "year": "years",
    "years": "years",
}
_FRACTION_ALLOWED: frozenset[str] = frozenset({"milliseconds", "seconds", "minutes", "hours"})
_COMPONENT = re.compile(r"\s*([+-]?)\s*(\d+(?:\.\d+)?)\s*([A-Za-z]+)\s*")
_KEYWORD = re.compile(r"^(\*|today|yesterday|t|y)(?=$|[\s+-])", re.IGNORECASE)


def parse_span(text: str | None) -> SpanParts:
    """間隔部（`[+|-]<数値><単位>` の繰り返し）を解析する。空文字と None は 0。"""
    if text is None or text.strip() == "":
        return SpanParts()
    values: dict[str, float] = {}
    pos = 0
    while pos < len(text):
        match = _COMPONENT.match(text, pos)
        if match is None or match.end() == pos:
            raise FormatException(f"invalid time interval: {text!r}")
        sign, number, unit_text = match.groups()
        unit = _UNITS.get(unit_text.lower())
        if unit is None:
            raise FormatException(f"unsupported time interval unit: {unit_text!r}")
        if "." in number and unit not in _FRACTION_ALLOWED:
            raise FormatException(f"fractions are not allowed for {unit_text!r}")
        amount = float(number) * (-1.0 if sign == "-" else 1.0)
        values[unit] = values.get(unit, 0.0) + amount
        pos = match.end()
    return SpanParts(
        years=int(values.get("years", 0.0)),
        months=int(values.get("months", 0.0)),
        days=int(values.get("days", 0.0) + values.get("weeks", 0.0) * 7),
        hours=values.get("hours", 0.0),
        minutes=values.get("minutes", 0.0),
        seconds=values.get("seconds", 0.0),
        milliseconds=values.get("milliseconds", 0.0),
    )


def add_span(time: datetime, span: SpanParts, timezone: tzinfo) -> datetime:
    """時刻に間隔を加える。年・月・日は現地時刻の暦で、時・分・秒・ミリ秒は経過時間で加える。"""
    result = time.astimezone(UTC)
    if span.years != 0 or span.months != 0 or span.days != 0:
        local = result.astimezone(timezone)
        total_months = local.year * 12 + (local.month - 1) + span.years * 12 + span.months
        year, month_index = divmod(total_months, 12)
        month = month_index + 1
        day = min(local.day, calendar.monthrange(year, month)[1])
        shifted = date(year, month, day) + timedelta(days=span.days)
        result = datetime.combine(shifted, local.timetz().replace(tzinfo=None)).replace(
            tzinfo=timezone
        )
        result = result.astimezone(UTC)
    return result + span.fixed_delta()


def local_midnight(time: datetime, timezone: tzinfo) -> datetime:
    """現地時刻でその日の 0 時を UTC で返す。"""
    local = time.astimezone(timezone)
    return datetime(local.year, local.month, local.day, tzinfo=timezone).astimezone(UTC)


def to_utc(value: datetime, timezone: tzinfo) -> datetime:
    """タイムゾーンのない datetime は現地時刻とみなして UTC に変換する。"""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone)
    return value.astimezone(UTC)


def _parse_absolute(text: str, timezone: tzinfo) -> datetime:
    try:
        value = datetime.fromisoformat(text.strip())
    except ValueError as error:
        raise FormatException(f"invalid absolute time: {text!r}") from error
    return to_utc(value, timezone)


def starts_relative(text: str | None) -> bool:
    """日時部を省略し、符号から始まる相対時刻か。"""
    return text is not None and text.strip()[:1] in ("+", "-")


def parse_time(text: str | None, reference: datetime | None = None) -> datetime:
    """時刻文字列を解析し、UTC の datetime を返す。

    reference は日時部を省略した相対時刻の基準（既定は現在時刻）。
    """
    environment = current_environment()
    timezone = environment.timezone
    now = environment.now.astimezone(UTC)
    base_for_relative = now if reference is None else reference.astimezone(UTC)
    stripped = "" if text is None else text.strip()
    if stripped == "":
        return now

    if stripped[0] in ("'", '"'):
        end = stripped.find(stripped[0], 1)
        if end < 0:
            raise FormatException(f"unterminated quoted time: {text!r}")
        base = _parse_absolute(stripped[1:end], timezone)
        return add_span(base, parse_span(stripped[end + 1 :]), timezone)

    keyword = _KEYWORD.match(stripped)
    if keyword is not None:
        name = keyword.group(1).lower()
        if name == "*":
            base = now
        elif name in ("today", "t"):
            base = local_midnight(now, timezone)
        else:
            base = add_span(local_midnight(now, timezone), SpanParts(days=-1), timezone)
        return add_span(base, parse_span(stripped[keyword.end() :]), timezone)

    if starts_relative(stripped):
        return add_span(base_for_relative, parse_span(stripped), timezone)

    return _parse_absolute(stripped, timezone)
