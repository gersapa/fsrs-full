"""Review log: an append-only record of one review."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import InvalidRetention, ValidationError
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_calendar import as_utc
from fsrs_core.kernel.study_day import StudyDay

from .overrides import RetentionSource


@dataclass(frozen=True, slots=True)
class ReviewLog:
    """Enriched record of a review.

    The py-fsrs optimizer only needs ``card_id``, ``rating``, ``review_time`` and
    ``duration_ms``. The remaining fields make study-day replay, statistics, and
    audits possible without re-deriving historical context.
    """

    id: ReviewLogId
    user_id: UserId
    card_id: CardId
    preset_id: PresetId
    preset_version: int
    sequence: int
    parameters_hash: str
    rating: Rating
    review_time: datetime
    study_day: StudyDay
    timezone: str
    day_start_hour: int
    utc_offset_minutes: int
    elapsed_study_days: int
    elapsed_engine_days: int
    effective_desired_retention: float
    retention_source: RetentionSource
    state_before: State
    step_before: int | None
    stability_before: float | None
    difficulty_before: float | None
    state_after: State
    step_after: int | None
    stability_after: float
    difficulty_after: float
    scheduled_interval_days: int
    scheduled_interval_seconds: int
    duration_ms: int | None
    created_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "review_time", as_utc(self.review_time))
        object.__setattr__(self, "created_at", as_utc(self.created_at))
        if self.preset_version < 0:
            raise ValidationError("preset_version must be non-negative")
        if self.sequence < 0:
            raise ValidationError("sequence must be non-negative")
        if not 0 <= self.day_start_hour <= 23:
            raise ValidationError("day_start_hour must be between 0 and 23")
        if self.elapsed_study_days < 0 or self.elapsed_engine_days < 0:
            raise ValidationError("elapsed day counts must be non-negative")
        if not 0 < self.effective_desired_retention < 1:
            raise InvalidRetention(self.effective_desired_retention)
        if self.scheduled_interval_days < 0 or self.scheduled_interval_seconds < 0:
            raise ValidationError("scheduled intervals must be non-negative")
        if self.duration_ms is not None and self.duration_ms < 0:
            raise ValidationError("duration_ms must be non-negative")
        if self.state_before is State.NEW:
            if self.step_before != 0:
                raise ValidationError("a first review must record step_before == 0")
            if self.stability_before is not None or self.difficulty_before is not None:
                raise ValidationError("a first review must not record memory state")
        elif self.state_before is State.REVIEW:
            if self.step_before is not None:
                raise ValidationError("a REVIEW review must not record a step_before")
            if self.stability_before is None or self.difficulty_before is None:
                raise ValidationError("a REVIEW review requires memory state before")
        elif self.state_before in (State.LEARNING, State.RELEARNING):
            if self.step_before is None or self.step_before < 0:
                raise ValidationError("learning reviews require a non-negative step_before")
            if self.stability_before is None or self.difficulty_before is None:
                raise ValidationError("learning reviews require memory state before")
        if self.state_after is State.NEW:
            raise ValidationError("a review cannot leave a card in NEW state")
        if self.state_after is State.REVIEW:
            if self.step_after is not None:
                raise ValidationError("a review cannot end in REVIEW with a step")
        elif self.state_after in (State.LEARNING, State.RELEARNING):
            if self.step_after is None or self.step_after < 0:
                raise ValidationError("a learning outcome requires a non-negative step")
