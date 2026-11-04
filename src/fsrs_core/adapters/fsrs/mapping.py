"""Domain <-> py-fsrs mapping.

This is the only package allowed to import ``fsrs``.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import fsrs

from fsrs_core.domain.card import Card
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.study_calendar import as_utc

_FSRS_STATE = {
    State.LEARNING: fsrs.State.Learning,
    State.REVIEW: fsrs.State.Review,
    State.RELEARNING: fsrs.State.Relearning,
}
_DOMAIN_STATE = {value: key for key, value in _FSRS_STATE.items()}


def to_fsrs_card(card: Card) -> fsrs.Card:
    state = fsrs.State.Learning if card.state is State.NEW else _FSRS_STATE[card.state]
    return fsrs.Card(
        card_id=card.id.int,
        state=state,
        step=card.step,
        stability=card.stability,
        difficulty=card.difficulty,
        due=as_utc(card.due),
        last_review=as_utc(card.last_review) if card.last_review is not None else None,
    )


def from_fsrs_state(state: fsrs.State) -> State:
    return _DOMAIN_STATE[state]


def to_fsrs_rating(rating: Rating) -> fsrs.Rating:
    return fsrs.Rating(rating.value)


def synthetic_last_review(at_utc: datetime, elapsed_engine_days: int) -> datetime:
    """Encode a whole-day study delta as an instant py-fsrs can consume.

    py-fsrs derives elapsed days from ``(review_time - last_review).days``. For a
    delta of 0 we need any value less than one day; the short-term formulas do
    not use the exact elapsed time.
    """
    at = as_utc(at_utc)
    if elapsed_engine_days >= 1:
        return at - timedelta(days=elapsed_engine_days)
    return at - timedelta(hours=1)
