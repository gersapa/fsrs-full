"""Card domain model: per-card FSRS memory state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from fsrs_core.kernel.enums import State
from fsrs_core.kernel.errors import InvalidRetention, ValidationError
from fsrs_core.kernel.ids import CardId, PresetId, UserId
from fsrs_core.kernel.study_calendar import as_utc


@dataclass(frozen=True, slots=True)
class Card:
    """A schedulable card.

    Parameters are not stored here: they live in the card's
    :class:`~fsrs_core.domain.preset.SchedulingPreset`. This object holds the
    individual memory state (stability, difficulty, state, step, due) plus an
    optional per-card desired-retention override.
    """

    id: CardId
    user_id: UserId
    preset_id: PresetId
    state: State
    step: int | None
    stability: float | None
    difficulty: float | None
    due: datetime
    last_review: datetime | None
    created_at: datetime
    updated_at: datetime
    reps: int = 0
    lapses: int = 0
    retention_override: float | None = None
    version: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "due", as_utc(self.due))
        object.__setattr__(self, "created_at", as_utc(self.created_at))
        object.__setattr__(self, "updated_at", as_utc(self.updated_at))
        if self.last_review is not None:
            object.__setattr__(self, "last_review", as_utc(self.last_review))

        if self.reps < 0:
            raise ValidationError("reps must be non-negative")
        if self.lapses < 0 or self.lapses > self.reps:
            raise ValidationError("lapses must be between 0 and reps")
        if self.version < 0:
            raise ValidationError("card version must be non-negative")
        if self.stability is not None and self.stability <= 0:
            raise ValidationError("stability must be positive")
        if self.difficulty is not None and not 1.0 <= self.difficulty <= 10.0:
            raise ValidationError("difficulty must be between 1 and 10")
        if self.retention_override is not None and not 0 < self.retention_override < 1:
            raise InvalidRetention(self.retention_override)

        if self.state is State.NEW:
            if self.step != 0:
                raise ValidationError("a NEW card must have step 0")
            if self.stability is not None or self.difficulty is not None:
                raise ValidationError("a NEW card must not have stability or difficulty")
            if self.last_review is not None:
                raise ValidationError("a NEW card must not have a last review")
            if self.reps != 0:
                raise ValidationError("a NEW card must have reps == 0")
            return

        if self.last_review is None or self.stability is None or self.difficulty is None:
            raise ValidationError(
                f"a {self.state.name} card requires last_review, stability, and difficulty"
            )
        if self.reps < 1:
            raise ValidationError("a reviewed card must have reps >= 1")
        if self.state is State.REVIEW:
            if self.step is not None:
                raise ValidationError("a REVIEW card must not have a learning step")
        elif self.state in (State.LEARNING, State.RELEARNING):
            if self.step is None or self.step < 0:
                raise ValidationError(f"a {self.state.name} card requires a non-negative step")
        else:
            raise ValidationError(f"unsupported card state: {self.state!r}")

    @property
    def is_new(self) -> bool:
        return self.state is State.NEW

    @classmethod
    def new(
        cls,
        user_id: UserId,
        preset_id: PresetId,
        now: datetime,
        card_id: UUID | None = None,
        *,
        retention_override: float | None = None,
    ) -> Card:
        instant = as_utc(now)
        return cls(
            id=CardId(card_id or uuid4()),
            user_id=user_id,
            preset_id=preset_id,
            state=State.NEW,
            step=0,
            stability=None,
            difficulty=None,
            due=instant,
            last_review=None,
            created_at=instant,
            updated_at=instant,
            retention_override=retention_override,
        )
