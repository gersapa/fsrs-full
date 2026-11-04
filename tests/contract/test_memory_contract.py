from __future__ import annotations

from uuid import uuid4

from fsrs_core.adapters.memory import MemoryStore, MemoryUnitOfWorkFactory
from fsrs_core.kernel.ids import UserId
from fsrs_core.ports.unit_of_work import UnitOfWork
from fsrs_core.testing.contracts import run_store_contract


class MemoryHarness:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.store = MemoryStore()
        self.factory = MemoryUnitOfWorkFactory(self.store)

    def new_user(self) -> UserId:
        return UserId(uuid4())

    def uow(self) -> UnitOfWork:
        return self.factory()


def test_memory_store_satisfies_contract() -> None:
    run_store_contract(MemoryHarness())
