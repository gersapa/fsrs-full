"""Clock abstraction for deterministic services."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from .errors import ValidationError


class Clock(Protocol):
    def now_utc(self) -> datetime: ...


@dataclass(frozen=True, slots=True)
class SystemClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class FixedClock:
    instant: datetime

    def __post_init__(self) -> None:
        if self.instant.tzinfo is None or self.instant.utcoffset() is None:
            raise ValidationError("FixedClock requires an aware datetime")
        object.__setattr__(self, "instant", self.instant.astimezone(UTC))

    def now_utc(self) -> datetime:
        return self.instant

    def advance(self, delta: timedelta) -> FixedClock:
        return FixedClock(self.instant + delta)
