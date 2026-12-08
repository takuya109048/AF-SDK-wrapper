from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from afsdk_fake import set_environment
from afsdk_fake.exceptions import FormatException
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan

NOW = datetime(2026, 3, 15, 10, 30, 0, tzinfo=UTC)
TOKYO = ZoneInfo("Asia/Tokyo")


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


class TestAFTimeParse:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("*", NOW),
            ("", NOW),
            ("  *  ", NOW),
            ("*-1d", utc(2026, 3, 14, 10, 30)),
            ("*+1h30m", utc(2026, 3, 15, 12, 0)),
            ("*-1h+30m", utc(2026, 3, 15, 10, 0)),
            ("*-1.5h", utc(2026, 3, 15, 9, 0)),
            ("*-500ms", NOW - timedelta(milliseconds=500)),
            ("*-2 hours", utc(2026, 3, 15, 8, 30)),
            ("*-1w", utc(2026, 3, 8, 10, 30)),
            ("*-1mo", utc(2026, 2, 15, 10, 30)),
            ("*-1y", utc(2025, 3, 15, 10, 30)),
            ("-1h", utc(2026, 3, 15, 9, 30)),
            ("T", utc(2026, 3, 15)),
            ("today", utc(2026, 3, 15)),
            ("T+8h", utc(2026, 3, 15, 8)),
            ("Y", utc(2026, 3, 14)),
            ("Yesterday-1d", utc(2026, 3, 13)),
            ("2026-01-01T00:00:00Z", utc(2026, 1, 1)),
            ("2026-01-01T09:00:00+09:00", utc(2026, 1, 1)),
            ("2026-01-01T00:00:00", utc(2026, 1, 1)),
            ("'2026-01-01T00:00:00Z'+1h", utc(2026, 1, 1, 1)),
        ],
    )
    def test_parses_supported_syntax(self, text: str, expected: datetime) -> None:
        with set_environment(now=NOW):
            assert AFTime(text).UtcTime == expected

    @pytest.mark.parametrize(
        "text",
        ["5h", "*-1x", "*-1.5d", "*-1wd", "Monday", "15", "2026", "*-01:00", "'2026-01-01", "*1h"],
    )
    def test_rejects_unsupported_syntax(self, text: str) -> None:
        with set_environment(now=NOW), pytest.raises(FormatException):
            AFTime(text)

    def test_today_uses_local_timezone(self) -> None:
        with set_environment(now=NOW, timezone=TOKYO):
            assert AFTime("T").UtcTime == utc(2026, 3, 14, 15)

    def test_naive_absolute_time_is_local_time(self) -> None:
        with set_environment(now=NOW, timezone=TOKYO):
            assert AFTime("2026-01-01T09:00:00").UtcTime == utc(2026, 1, 1)

    def test_month_arithmetic_clamps_day(self) -> None:
        with set_environment(now=utc(2026, 3, 31, 12)):
            assert AFTime("*-1mo").UtcTime == utc(2026, 2, 28, 12)

    def test_day_arithmetic_follows_local_calendar_across_dst(self) -> None:
        new_york = ZoneInfo("America/New_York")
        # 2026-03-08 は米国の夏時間開始日。1 日前は 23 時間前になる
        with set_environment(now=utc(2026, 3, 8, 17), timezone=new_york):
            assert AFTime("*-1d").UtcTime == utc(2026, 3, 7, 18)
            assert AFTime("*-24h").UtcTime == utc(2026, 3, 7, 17)


class TestAFTimeConstruction:
    def test_from_datetime_and_seconds(self) -> None:
        assert AFTime(utc(2026, 1, 1)).UtcSeconds == 1767225600.0
        assert AFTime(1767225600.0).UtcTime == utc(2026, 1, 1)

    def test_rejects_int_because_ticks_and_seconds_are_ambiguous(self) -> None:
        with pytest.raises(TypeError):
            AFTime(1767225600)  # type: ignore[arg-type]

    def test_now_and_local_time(self) -> None:
        with set_environment(now=NOW, timezone=TOKYO):
            assert AFTime.Now.UtcTime == NOW
            assert AFTime.Now.LocalTime == NOW.astimezone(TOKYO)

    def test_ordering_and_equality(self) -> None:
        early, late = AFTime(utc(2026, 1, 1)), AFTime(utc(2026, 1, 2))
        assert early < late and late > early and early <= early
        assert early == AFTime(utc(2026, 1, 1))
        assert len({early, AFTime(utc(2026, 1, 1))}) == 1


class TestAFTimeSpan:
    def test_parse_components(self) -> None:
        span = AFTimeSpan.Parse("1y2mo3d4h5m6s7ms")
        assert (span.Years, span.Months, span.Days) == (1, 2, 3)
        assert (span.Hours, span.Minutes, span.Seconds, span.Milliseconds) == (4, 5, 6, 7)

    def test_parse_empty_is_zero(self) -> None:
        assert AFTimeSpan.Parse("") == AFTimeSpan.Zero
        assert AFTimeSpan.Parse(None) == AFTimeSpan.Zero

    def test_parse_rejects_time_of_day_form(self) -> None:
        with pytest.raises(FormatException):
            AFTimeSpan.Parse("01:00:00")

    def test_add_and_negate(self) -> None:
        span = AFTimeSpan.Parse("1d2h")
        start = AFTime(utc(2026, 1, 1))
        assert span.Add(start).UtcTime == utc(2026, 1, 2, 2)
        assert span.Negate().Add(start).UtcTime == utc(2025, 12, 30, 22)
        assert not span.IsNegative
        assert span.Negate().IsNegative

    def test_from_timedelta(self) -> None:
        span = AFTimeSpan(timedelta(minutes=90))
        assert span.Add(AFTime(utc(2026, 1, 1))).UtcTime == utc(2026, 1, 1, 1, 30)


class TestAFTimeRange:
    def test_absolute_strings(self) -> None:
        with set_environment(now=NOW):
            time_range = AFTimeRange("*-1d", "*")
        assert time_range.StartTime.UtcTime == utc(2026, 3, 14, 10, 30)
        assert time_range.EndTime.UtcTime == NOW
        assert time_range.Span == timedelta(days=1)

    def test_relative_start_is_relative_to_end(self) -> None:
        with set_environment(now=NOW):
            time_range = AFTimeRange("-2h", "T")
        assert time_range.StartTime.UtcTime == utc(2026, 3, 14, 22)
        assert time_range.EndTime.UtcTime == utc(2026, 3, 15)

    def test_relative_end_is_relative_to_start(self) -> None:
        with set_environment(now=NOW):
            time_range = AFTimeRange("T", "+3h")
        assert time_range.EndTime.UtcTime == utc(2026, 3, 15, 3)

    def test_descending_range_is_allowed(self) -> None:
        with set_environment(now=NOW):
            time_range = AFTimeRange("*", "*-1h")
        assert time_range.Span == timedelta(hours=-1)

    def test_from_aftime(self) -> None:
        start, end = AFTime(utc(2026, 1, 1)), AFTime(utc(2026, 1, 2))
        assert AFTimeRange(start, end) == AFTimeRange(start, end)

    def test_rejects_mixed_argument_types(self) -> None:
        with pytest.raises(TypeError):
            AFTimeRange(AFTime(utc(2026, 1, 1)), "*")
