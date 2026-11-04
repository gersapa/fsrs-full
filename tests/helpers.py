from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

from fsrs_core.adapters.memory import MemoryUnitOfWorkFactory
from fsrs_core.domain import Card, SchedulingPreset
from fsrs_core.kernel.enums import State
from fsrs_core.kernel.ids import CardId, UserId


def add_card(
    uow_factory: MemoryUnitOfWorkFactory,
    user: UserId,
    card: Card,
) -> Card:
    with uow_factory() as uow:
        uow.cards.add(user, card)
        uow.commit()
    return card


def make_review_card(
    user: UserId,
    preset: SchedulingPreset,
    at: datetime,
    *,
    stability: float = 10.0,
    difficulty: float = 5.0,
    due: datetime | None = None,
    last_review_days: int = 10,
    retention_override: float | None = None,
    card_id: CardId | None = None,
) -> Card:
    return Card(
        id=card_id or CardId(uuid4()),
        user_id=user,
        preset_id=preset.id,
        state=State.REVIEW,
        step=None,
        stability=stability,
        difficulty=difficulty,
        due=due or at,
        last_review=at - timedelta(days=last_review_days),
        created_at=at,
        updated_at=at,
        reps=5,
        lapses=0,
        retention_override=retention_override,
    )


def make_learning_card(
    user: UserId,
    preset: SchedulingPreset,
    at: datetime,
    *,
    step: int = 1,
    due: datetime | None = None,
    last_review_minutes: int = 10,
) -> Card:
    return Card(
        id=CardId(uuid4()),
        user_id=user,
        preset_id=preset.id,
        state=State.LEARNING,
        step=step,
        stability=2.3065,
        difficulty=5.0,
        due=due or at,
        last_review=at - timedelta(minutes=last_review_minutes),
        created_at=at,
        updated_at=at,
        reps=1,
        lapses=0,
    )
