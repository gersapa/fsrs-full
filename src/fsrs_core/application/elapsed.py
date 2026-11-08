"""The one elapsed-day rule shared by reviews, replay and forecasts."""

from __future__ import annotations

from datetime import datetime, timedelta

from fsrs_core.domain.card import Card
from fsrs_core.kernel.enums import State
from fsrs_core.kernel.study_calendar import StudyCalendar


def elapsed_days(card: Card, at: datetime, calendar: StudyCalendar) -> tuple[int, int]:
    """Return ``(elapsed_study_days, elapsed_engine_days)`` for a review at ``at``.

    New cards have no history. Learning and relearning cards that are reviewed
    less than 24 real hours apart pass zero engine days even when the study day
    changed, because py-fsrs treats them as same-day steps; every other reviewed
    card passes the pure study-day delta.
    """
    if card.state is State.NEW or card.last_review is None:
        return 0, 0
    study_days = calendar.elapsed_study_days(card.last_review, at)
    if card.state in (State.LEARNING, State.RELEARNING):
        real_elapsed = at - card.last_review
        engine_days = 0 if real_elapsed < timedelta(days=1) else study_days
        return study_days, engine_days
    return study_days, study_days
