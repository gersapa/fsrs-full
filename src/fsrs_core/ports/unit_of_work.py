"""Transaction boundary shared by the scheduling services and the DB module."""

from __future__ import annotations

from typing import Protocol, Self

from .repositories import (
    CardRepository,
    PresetRepository,
    ReviewLogRepository,
    UserSettingsRepository,
)


class UnitOfWork(Protocol):
    cards: CardRepository
    review_logs: ReviewLogRepository
    presets: PresetRepository
    settings: UserSettingsRepository

    def __enter__(self) -> Self: ...

    def __exit__(self, *exc: object) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> UnitOfWork: ...
