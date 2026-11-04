"""Queue ordering policy (priority/randomization plug in here later)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from fsrs_core.domain.dto import QueueBucket, QueueItem

_BUCKET_ORDER = {
    QueueBucket.LEARNING: 0,
    QueueBucket.REVIEW: 1,
    QueueBucket.NEW: 2,
}


class QueuePolicy(Protocol):
    def order(self, items: Sequence[QueueItem]) -> Sequence[QueueItem]: ...


class DueFirstPolicy:
    """Learning, then review by due, then new by creation; deterministic tie-break."""

    def order(self, items: Sequence[QueueItem]) -> Sequence[QueueItem]:
        return tuple(
            sorted(
                items,
                key=lambda item: (
                    _BUCKET_ORDER[item.bucket],
                    item.due,
                    item.card.id,
                ),
            )
        )
