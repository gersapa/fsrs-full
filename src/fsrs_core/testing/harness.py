"""Harness protocol for the reusable store contract suite."""

from __future__ import annotations

from typing import Protocol

from fsrs_core.kernel.ids import UserId
from fsrs_core.ports.unit_of_work import UnitOfWork


class StoreHarness(Protocol):
    """A DB adapter supplies these three operations to run the contract suite."""

    def reset(self) -> None:
        """Reset all persisted state."""
        ...

    def new_user(self) -> UserId:
        """Return a fresh user ID."""
        ...

    def uow(self) -> UnitOfWork:
        """Open a unit of work."""
        ...
