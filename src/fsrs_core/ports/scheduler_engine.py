"""Scheduling engine port."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol

from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.kernel.enums import Rating


class SchedulerEngine(Protocol):
    """Pure scheduling engine: card state + rating -> new state.

    Elapsed counts are passed in, never re-derived inside the engine. This keeps
    the study-day policy in one place and makes a future engine swap possible.
    """

    def validate_config(self, config: SchedulerConfig) -> None: ...

    def review(
        self,
        card: Card,
        rating: Rating,
        at_utc: datetime,
        elapsed_study_days: int,
        elapsed_engine_days: int,
        config: SchedulerConfig,
        *,
        duration_ms: int | None = None,
        fuzzing: bool | None = None,
        fuzz_draw: float | None = None,
    ) -> ReviewOutcome: ...

    def preview(
        self,
        card: Card,
        at_utc: datetime,
        elapsed_study_days: int,
        elapsed_engine_days: int,
        config: SchedulerConfig,
    ) -> Mapping[Rating, ReviewOutcome]: ...

    def retrievability(
        self,
        card: Card,
        at_utc: datetime,
        elapsed_engine_days: int,
        config: SchedulerConfig,
    ) -> float: ...
