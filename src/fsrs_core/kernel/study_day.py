"""A calendar date used as a study-day label."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta


@dataclass(frozen=True, order=True, slots=True)
class StudyDay:
    """A study-day label, distinct from a UTC instant.

    The value must be a ``date``; a ``datetime`` is rejected because a study day
    is a calendar label, not a point in time.
    """

    value: date

    def __post_init__(self) -> None:
        if isinstance(self.value, datetime):
            raise TypeError("StudyDay requires a date, not a datetime")

    def add_days(self, days: int) -> StudyDay:
        return StudyDay(self.value + timedelta(days=days))

    def days_until(self, other: StudyDay) -> int:
        return (other.value - self.value).days

    def __str__(self) -> str:
        return self.value.isoformat()

    @classmethod
    def from_date(cls, value: date) -> StudyDay:
        return cls(value)
