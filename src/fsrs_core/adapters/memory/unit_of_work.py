"""In-memory unit of work with serialized write transactions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self

from fsrs_core.ports.repositories import (
    CardRepository,
    PresetRepository,
    ReviewLogRepository,
    UserSettingsRepository,
)
from fsrs_core.ports.unit_of_work import UnitOfWork

from .repositories import (
    MemoryCardRepository,
    MemoryPresetRepository,
    MemoryReviewLogRepository,
    MemoryUserSettingsRepository,
)
from .store import MemoryStore


class MemoryUnitOfWork:
    """A serialized transaction over a :class:`MemoryStore`.

    Writes are serialized by the store lock for the whole transaction, which
    makes rollback and daily-slot claims exact for tests. Nested transactions are
    not supported.
    """

    def __init__(self, store: MemoryStore) -> None:
        self._store = store
        self.cards: CardRepository = MemoryCardRepository(store)
        self.review_logs: ReviewLogRepository = MemoryReviewLogRepository(store)
        self.presets: PresetRepository = MemoryPresetRepository(store)
        self.settings: UserSettingsRepository = MemoryUserSettingsRepository(store)
        self._entered = False
        self._committed = False

    def __enter__(self) -> Self:
        self._store.lock.acquire()
        self._store.begin()
        self._entered = True
        self._committed = False
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            if not self._committed:
                self._store.rollback()
        finally:
            if self._entered:
                self._store.lock.release()
                self._entered = False

    def commit(self) -> None:
        self._store.commit()
        self._committed = True

    def rollback(self) -> None:
        self._store.rollback()
        self._committed = False


@dataclass(frozen=True, slots=True)
class MemoryUnitOfWorkFactory:
    store: MemoryStore

    def __call__(self) -> UnitOfWork:
        return MemoryUnitOfWork(self.store)
