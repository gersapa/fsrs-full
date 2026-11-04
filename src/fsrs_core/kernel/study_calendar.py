"""Study-day arithmetic with timezone and DST handling."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import InvalidTimezone, ValidationError
from .study_day import StudyDay


def as_utc(value: datetime) -> datetime:
    """Return an aware datetime normalised to UTC, rejecting naive values."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValidationError("datetime must be timezone-aware")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class StudyCalendar:
    """Maps UTC instants to study-day labels for one user.

    A study day starts at ``day_start_hour`` in the user's local timezone. An
    instant before that hour belongs to the previous calendar date. The calendar
    handles DST gaps by moving a nonexistent boundary forward, and treats a 23h or
    25h local day as exactly one study-day step.
    """

    tz: ZoneInfo
    day_start_hour: int = 4

    def __post_init__(self) -> None:
        if not isinstance(self.tz, ZoneInfo):
            raise InvalidTimezone(str(self.tz))
        if not 0 <= self.day_start_hour <= 23:
            raise ValidationError("day_start_hour must be between 0 and 23")

    @classmethod
    def from_timezone(cls, name: str, day_start_hour: int = 4) -> StudyCalendar:
        try:
            tz = ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise InvalidTimezone(name) from exc
        return cls(tz=tz, day_start_hour=day_start_hour)

    def study_day(self, at_utc: datetime) -> StudyDay:
        local = as_utc(at_utc).astimezone(self.tz)
        if local.hour < self.day_start_hour:
            return StudyDay(local.date() - timedelta(days=1))
        return StudyDay(local.date())

    def day_start(self, day: StudyDay) -> datetime:
        return self._boundary(day.value)

    def day_end(self, day: StudyDay) -> datetime:
        return self._boundary(day.add_days(1).value)

    def day_bounds(self, day: StudyDay) -> tuple[datetime, datetime]:
        return self.day_start(day), self.day_end(day)

    def start_of_day(self, day: StudyDay) -> datetime:
        return self.day_start(day)

    def add_days(self, day: StudyDay, days: int) -> StudyDay:
        return day.add_days(days)

    def elapsed_study_days(self, last_utc: datetime, now_utc: datetime) -> int:
        last_day = self.study_day(last_utc)
        now_day = self.study_day(now_utc)
        return max(0, last_day.days_until(now_day))

    def _boundary(self, day: date) -> datetime:
        requested = datetime(day.year, day.month, day.day, self.day_start_hour)
        local = requested.replace(tzinfo=self.tz)
        utc = local.astimezone(UTC)
        back = utc.astimezone(self.tz)
        if back.replace(tzinfo=None) == requested:
            # The boundary exists. Ambiguous fall-back times use fold=0 (the
            # first occurrence), which is the intended study-day start.
            return utc

        # The requested wall time is inside a DST gap. Find the first real
        # instant on this date whose local wall time is at/after the request;
        # that is the transition instant (e.g. 03:45, not 04:00).
        candidate = utc - timedelta(hours=3)
        limit = utc + timedelta(hours=3)
        while candidate <= limit:
            local_candidate = candidate.astimezone(self.tz)
            if (
                local_candidate.date() == day
                and local_candidate.replace(tzinfo=None) >= requested
            ):
                return candidate
            candidate += timedelta(minutes=1)
        return utc
