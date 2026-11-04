from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from fsrs_core.kernel.errors import InvalidTimezone, ValidationError
from fsrs_core.kernel.study_calendar import StudyCalendar
from fsrs_core.kernel.study_day import StudyDay

BERLIN = StudyCalendar.from_timezone("Europe/Berlin", 4)


def utc(
    year: int,
    month: int,
    day: int,
    hour: int = 0,
    minute: int = 0,
    second: int = 0,
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def test_before_boundary_belongs_to_previous_day() -> None:
    assert BERLIN.study_day(utc(2026, 10, 30, 2, 59)) == StudyDay(date(2026, 10, 29))
    assert BERLIN.study_day(utc(2026, 10, 30, 3, 0)) == StudyDay(date(2026, 10, 30))


def test_day_bounds_partition_study_days() -> None:
    zones = [
        "Europe/Berlin",
        "America/New_York",
        "Asia/Kathmandu",
        "Australia/Lord_Howe",
        "America/Santiago",
    ]
    days = [
        date(2026, 1, 15),
        date(2026, 3, 29),
        date(2026, 10, 4),
        date(2026, 10, 25),
        date(2026, 12, 31),
    ]
    for zone in zones:
        calendar = StudyCalendar.from_timezone(zone)
        for day in days:
            study_day = StudyDay(day)
            start = calendar.day_start(study_day)
            end = calendar.day_end(study_day)
            assert start < end
            assert calendar.study_day(start) == study_day
            assert calendar.study_day(end - timedelta(microseconds=1)) == study_day
            assert calendar.study_day(end) == study_day.add_days(1)


def test_spring_forward_day_is_23_hours() -> None:
    day = StudyDay(date(2026, 3, 28))
    start = BERLIN.day_start(day)
    end = BERLIN.day_end(day)
    assert start == utc(2026, 3, 28, 3, 0)
    assert end == utc(2026, 3, 29, 2, 0)
    assert end - start == timedelta(hours=23)


def test_fall_back_day_is_25_hours() -> None:
    day = StudyDay(date(2026, 10, 24))
    start = BERLIN.day_start(day)
    end = BERLIN.day_end(day)
    assert start == utc(2026, 10, 24, 2, 0)
    assert end == utc(2026, 10, 25, 3, 0)
    assert end - start == timedelta(hours=25)


def test_same_study_day_can_exceed_24_hours() -> None:
    start = utc(2026, 10, 24, 2, 0)
    later = utc(2026, 10, 25, 2, 30)
    assert BERLIN.study_day(start) == StudyDay(date(2026, 10, 24))
    assert BERLIN.study_day(later) == StudyDay(date(2026, 10, 24))
    assert later - start > timedelta(hours=24)
    assert BERLIN.elapsed_study_days(start, later) == 0


def test_consecutive_study_days_can_be_one_minute_apart() -> None:
    before = utc(2026, 10, 30, 2, 59)
    after = utc(2026, 10, 30, 3, 0)
    assert BERLIN.study_day(before) == StudyDay(date(2026, 10, 29))
    assert BERLIN.study_day(after) == StudyDay(date(2026, 10, 30))
    assert BERLIN.elapsed_study_days(before, after) == 1


def test_spring_forward_minute_apart_is_one_study_day() -> None:
    before = utc(2026, 3, 29, 1, 59)
    after = utc(2026, 3, 29, 2, 0)
    assert BERLIN.study_day(before) == StudyDay(date(2026, 3, 28))
    assert BERLIN.study_day(after) == StudyDay(date(2026, 3, 29))
    assert BERLIN.elapsed_study_days(before, after) == 1


def test_negative_elapsed_clamps_to_zero() -> None:
    later = utc(2026, 10, 30, 9, 0)
    earlier = utc(2026, 10, 29, 9, 0)
    assert BERLIN.elapsed_study_days(later, earlier) == 0


def test_half_hour_offset_boundary() -> None:
    calendar = StudyCalendar.from_timezone("Asia/Kathmandu", 4)
    before = utc(2026, 10, 29, 22, 14)
    after = utc(2026, 10, 29, 22, 15)
    assert calendar.study_day(before) == StudyDay(date(2026, 10, 29))
    assert calendar.study_day(after) == StudyDay(date(2026, 10, 30))


@pytest.mark.parametrize("hour", [0, 2, 4, 23])
def test_day_start_hour_round_trip(hour: int) -> None:
    calendar = StudyCalendar.from_timezone("Europe/Berlin", hour)
    day = StudyDay(date(2026, 10, 30))
    start = calendar.day_start(day)
    assert calendar.study_day(start) == day
    assert calendar.study_day(calendar.day_end(day) - timedelta(microseconds=1)) == day


def test_day_start_hour_zero_and_23() -> None:
    midnight = StudyCalendar.from_timezone("Europe/Berlin", 0)
    assert midnight.study_day(utc(2026, 10, 30, 22, 59)) == StudyDay(date(2026, 10, 30))
    assert midnight.study_day(utc(2026, 10, 30, 23, 0)) == StudyDay(date(2026, 10, 31))

    late = StudyCalendar.from_timezone("Europe/Berlin", 23)
    assert late.study_day(utc(2026, 10, 30, 21, 59)) == StudyDay(date(2026, 10, 29))
    assert late.study_day(utc(2026, 10, 30, 22, 0)) == StudyDay(date(2026, 10, 30))


def test_dst_gap_boundary_is_the_first_real_instant() -> None:
    # Pacific/Chatham jumps from 02:45 to 03:45 on 2026-09-27. A 03:00 boundary
    # does not exist; the first real instant of the study day is 03:45 (14:00Z),
    # not 04:00 (14:15Z).
    calendar = StudyCalendar.from_timezone("Pacific/Chatham", 3)
    day = StudyDay(date(2026, 9, 27))
    start = calendar.day_start(day)
    assert start == utc(2026, 9, 26, 14, 0)
    assert calendar.study_day(start) == day

    inside = utc(2026, 9, 26, 14, 5)  # 03:50 local on Sep 27
    assert calendar.study_day(inside) == day
    assert calendar.day_start(day) <= inside < calendar.day_end(day)


def test_lord_howe_half_hour_dst() -> None:
    calendar = StudyCalendar.from_timezone("Australia/Lord_Howe", 4)
    spring = StudyDay(date(2026, 10, 3))
    autumn = StudyDay(date(2026, 4, 4))
    assert calendar.day_end(spring) - calendar.day_start(spring) == timedelta(hours=23, minutes=30)
    assert calendar.day_end(autumn) - calendar.day_start(autumn) == timedelta(hours=24, minutes=30)


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValidationError):
        BERLIN.study_day(datetime(2026, 10, 30, 9, 0))


def test_invalid_timezone_is_rejected() -> None:
    with pytest.raises(InvalidTimezone):
        StudyCalendar.from_timezone("Not/AZone")


def test_invalid_day_start_hour_is_rejected() -> None:
    with pytest.raises(ValidationError):
        StudyCalendar(ZoneInfo("UTC"), 24)


def test_study_day_rejects_datetime() -> None:
    with pytest.raises(TypeError):
        StudyDay(datetime(2026, 10, 30))  # type: ignore[arg-type]
