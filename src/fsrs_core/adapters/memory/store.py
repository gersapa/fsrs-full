"""In-memory storage used by tests and the CLI demo."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import RLock
from typing import Any

from fsrs_core.domain.card import Card
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.settings import UserSettings
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_day import StudyDay
from fsrs_core.ports.repositories import DailySlotKind

SlotKey = tuple[UserId, PresetId, DailySlotKind, StudyDay]


@dataclass(frozen=True, slots=True)
class _Snapshot:
    cards: dict[CardId, Card]
    review_logs: dict[ReviewLogId, ReviewLog]
    presets: dict[PresetId, SchedulingPreset]
    settings: dict[UserId, UserSettings]
    reservations: dict[SlotKey, int]


@dataclass
class MemoryStore:
    """Dict-backed storage with a single serialized write transaction.

    The in-memory adapter intentionally serializes writes with one re-entrant
    lock. That makes rollback and daily-limit claims exact for tests; a real DB
    adapter must provide the concurrency guarantees in ``docs/db-contract.md``.
    """

    cards: dict[CardId, Card] = field(default_factory=dict)
    review_logs: dict[ReviewLogId, ReviewLog] = field(default_factory=dict)
    presets: dict[PresetId, SchedulingPreset] = field(default_factory=dict)
    settings: dict[UserId, UserSettings] = field(default_factory=dict)
    reservations: dict[SlotKey, int] = field(default_factory=dict)
    lock: Any = field(default_factory=RLock)
    _snapshot: _Snapshot | None = None

    def begin(self) -> None:
        self._snapshot = _Snapshot(
            cards=dict(self.cards),
            review_logs=dict(self.review_logs),
            presets=dict(self.presets),
            settings=dict(self.settings),
            reservations=dict(self.reservations),
        )

    def commit(self) -> None:
        # Committed review logs now represent their daily slots.
        self.reservations.clear()
        self._snapshot = None

    def rollback(self) -> None:
        snapshot = self._snapshot
        if snapshot is None:
            return
        self.cards.clear()
        self.cards.update(snapshot.cards)
        self.review_logs.clear()
        self.review_logs.update(snapshot.review_logs)
        self.presets.clear()
        self.presets.update(snapshot.presets)
        self.settings.clear()
        self.settings.update(snapshot.settings)
        self.reservations.clear()
        self.reservations.update(snapshot.reservations)
        self._snapshot = None
