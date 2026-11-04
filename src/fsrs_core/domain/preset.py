"""Scheduling preset: the Anki-style unit of FSRS configuration."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fsrs_core.kernel.errors import ValidationError
from fsrs_core.kernel.ids import PresetId, UserId
from fsrs_core.kernel.study_calendar import as_utc

from .config import DailyLimits, SchedulerConfig


@dataclass(frozen=True, slots=True)
class SchedulingPreset:
    """Shared FSRS parameters, retention, and daily limits.

    Cards reference a preset; several cards (and, in the future, several decks)
    may share one. Updating a preset affects future reviews only.
    """

    id: PresetId
    user_id: UserId
    name: str
    scheduler: SchedulerConfig
    limits: DailyLimits
    created_at: datetime
    updated_at: datetime
    version: int = 0

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValidationError("preset name must not be empty")
        if self.version < 0:
            raise ValidationError("preset version must be non-negative")
        object.__setattr__(self, "created_at", as_utc(self.created_at))
        object.__setattr__(self, "updated_at", as_utc(self.updated_at))

    @classmethod
    def default(
        cls,
        user_id: UserId,
        name: str = "Default",
        *,
        now: datetime | None = None,
        preset_id: UUID | None = None,
    ) -> SchedulingPreset:
        created = as_utc(now or datetime.now(UTC))
        return cls(
            id=PresetId(preset_id or uuid4()),
            user_id=user_id,
            name=name,
            scheduler=SchedulerConfig(),
            limits=DailyLimits(),
            created_at=created,
            updated_at=created,
        )

    def with_scheduler(self, scheduler: SchedulerConfig, *, now: datetime) -> SchedulingPreset:
        """Return a modified preset; persistence owns the version increment."""
        return replace(
            self,
            scheduler=scheduler,
            updated_at=as_utc(now),
        )

    def with_limits(self, limits: DailyLimits, *, now: datetime) -> SchedulingPreset:
        """Return a modified preset; persistence owns the version increment."""
        return replace(
            self,
            limits=limits,
            updated_at=as_utc(now),
        )
