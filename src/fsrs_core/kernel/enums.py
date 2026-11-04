"""Ratings and card states.

``Rating`` mirrors py-fsrs. ``State`` adds a domain-only ``NEW`` state; py-fsrs
represents a new card as ``Learning`` with ``step=0``.
"""

from __future__ import annotations

from enum import IntEnum


class Rating(IntEnum):
    AGAIN = 1
    HARD = 2
    GOOD = 3
    EASY = 4


class State(IntEnum):
    NEW = 0
    LEARNING = 1
    REVIEW = 2
    RELEARNING = 3
