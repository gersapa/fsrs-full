"""Per-user scheduling settings that are not part of a preset."""

from __future__ import annotations

from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fsrs_core.kernel.errors import InvalidTimezone, ValidationError
from fsrs_core.kernel.ids import PresetId, UserId
from fsrs_core.kernel.study_calendar import StudyCalendar


@dataclass(frozen=True, slots=True)
class UserSettings:
    user_id: UserId
    timezone: str
    day_start_hour: int = 4
    default_preset_id: PresetId | None = None
    version: int = 0

    def __post_init__(self) -> None:
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise InvalidTimezone(self.timezone) from exc
        if not 0 <= self.day_start_hour <= 23:
            raise ValidationError("day_start_hour must be between 0 and 23")
        if self.version < 0:
            raise ValidationError("settings version must be non-negative")

    @property
    def calendar(self) -> StudyCalendar:
        return StudyCalendar(ZoneInfo(self.timezone), self.day_start_hour)
