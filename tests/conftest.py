from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from fsrs_core.adapters.fsrs import PyFsrsEngine
from fsrs_core.adapters.memory import MemoryStore, MemoryUnitOfWorkFactory
from fsrs_core.domain import SchedulingPreset, UserSettings
from fsrs_core.kernel.ids import UserId


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 10, 30, 9, 0, tzinfo=UTC)


@pytest.fixture
def user() -> UserId:
    return UserId(uuid4())


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def uow_factory(store: MemoryStore) -> MemoryUnitOfWorkFactory:
    return MemoryUnitOfWorkFactory(store)


@pytest.fixture
def engine() -> PyFsrsEngine:
    return PyFsrsEngine()


@pytest.fixture
def seeded(
    uow_factory: MemoryUnitOfWorkFactory,
    user: UserId,
    now: datetime,
) -> tuple[SchedulingPreset, UserSettings]:
    preset = SchedulingPreset.default(user, now=now)
    settings = UserSettings(user_id=user, timezone="Europe/Berlin")
    with uow_factory() as uow:
        uow.presets.add(user, preset)
        uow.settings.save(settings, expected_version=0)
        uow.commit()
    return preset, settings
