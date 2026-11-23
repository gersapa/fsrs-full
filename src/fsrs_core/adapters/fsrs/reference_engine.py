"""Reference py-fsrs implementation of the SchedulerEngine port.

This module is the *old* engine, kept verbatim so the parity harness has something
to compare against. It is **never** used in production: importing it pulls in
``py-fsrs``, which is a dev-only dependency. Only tests may import it --

* :mod:`tests.parity.reference_scheduler` replays the frozen corpus through it;
* :mod:`tests.parity.corpus` generates legal multi-review chains with it.

The shipping engine is :class:`fsrs_core.adapters.fsrs.engine.RustFsrsEngine`,
which :mod:`fsrs_core.adapters.fsrs` exports as ``PyFsrsEngine`` so the consumer
app keeps importing the same name.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime

import fsrs

from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import InvalidSchedulerConfig, SchedulerEngineError
from fsrs_core.kernel.study_calendar import as_utc

from .mapping import (
    from_fsrs_state,
    synthetic_last_review,
    to_fsrs_card,
    to_fsrs_rating,
)


class ReferencePyFsrsEngine:
    """FSRS-6 engine backed by the official py-fsrs package (dev/parity only)."""

    def validate_config(self, config: SchedulerConfig) -> None:
        self._scheduler(config, fuzzing=False)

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
    ) -> ReviewOutcome:
        # The keyword exists for structural compatibility with ``SchedulerEngine``.
        # py-fsrs draws its own random number, so an injected draw cannot be honoured.
        if fuzz_draw is not None:
            raise SchedulerEngineError(
                "py-fsrs cannot inject an interval fuzz draw; "
                "use RustFsrsEngine for reproducible fuzzing"
            )
        at = as_utc(at_utc)
        fsrs_card = to_fsrs_card(card)
        if card.last_review is not None:
            fsrs_card = replace(
                fsrs_card,
                last_review=synthetic_last_review(at, elapsed_engine_days),
            )
        scheduler = self._scheduler(
            config,
            fuzzing=config.enable_fuzzing if fuzzing is None else fuzzing,
        )
        try:
            updated, _ = scheduler.review_card(
                fsrs_card,
                to_fsrs_rating(rating),
                review_datetime=at,
                review_duration=duration_ms,
            )
        except Exception as exc:  # py-fsrs raises ValueError / RuntimeError
            raise SchedulerEngineError(str(exc)) from exc

        if updated.stability is None or updated.difficulty is None:
            raise SchedulerEngineError("py-fsrs returned an incomplete memory state")

        state_after = from_fsrs_state(updated.state)
        due_raw = as_utc(updated.due)
        interval_seconds = max(0, int((due_raw - at).total_seconds()))
        interval_days = interval_seconds // 86400 if state_after is State.REVIEW else 0

        return ReviewOutcome(
            rating=rating,
            state_before=card.state,
            step_before=card.step,
            stability_before=card.stability,
            difficulty_before=card.difficulty,
            state_after=state_after,
            step_after=updated.step,
            stability_after=updated.stability,
            difficulty_after=updated.difficulty,
            due_raw=due_raw,
            interval_days=interval_days,
            interval_seconds=interval_seconds,
            elapsed_study_days=elapsed_study_days,
            elapsed_engine_days=elapsed_engine_days,
        )

    def preview(
        self,
        card: Card,
        at_utc: datetime,
        elapsed_study_days: int,
        elapsed_engine_days: int,
        config: SchedulerConfig,
    ) -> Mapping[Rating, ReviewOutcome]:
        return {
            rating: self.review(
                card,
                rating,
                at_utc,
                elapsed_study_days,
                elapsed_engine_days,
                config,
                fuzzing=False,
            )
            for rating in Rating
        }

    def retrievability(
        self,
        card: Card,
        at_utc: datetime,
        elapsed_engine_days: int,
        config: SchedulerConfig,
    ) -> float:
        if card.last_review is None or card.stability is None:
            return 0.0
        at = as_utc(at_utc)
        fsrs_card = to_fsrs_card(card)
        fsrs_card = replace(
            fsrs_card,
            last_review=synthetic_last_review(at, elapsed_engine_days),
        )
        scheduler = self._scheduler(config, fuzzing=False)
        return float(scheduler.get_card_retrievability(fsrs_card, current_datetime=at))

    @staticmethod
    def _scheduler(config: SchedulerConfig, *, fuzzing: bool) -> fsrs.Scheduler:
        try:
            return fsrs.Scheduler(
                parameters=config.parameters,
                desired_retention=config.desired_retention,
                learning_steps=config.learning_steps,
                relearning_steps=config.relearning_steps,
                maximum_interval=config.maximum_interval,
                enable_fuzzing=fuzzing,
            )
        except ValueError as exc:
            raise InvalidSchedulerConfig(str(exc)) from exc
