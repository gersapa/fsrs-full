"""Rust implementation of the SchedulerEngine port.

Every FSRS-6 formula and the whole card state machine live in
``crates/fsrs-full-core``; this module is the thin boundary that converts the
domain objects into the primitives ``fsrs_core._native`` accepts and converts the
returned interval back into a ``datetime``.

Only primitives cross into Rust: no ``datetime``, no ``timedelta``, no timezone,
no UUID. Elapsed time always travels as ``elapsed_engine_days``, which the study
calendar computed -- the engine never re-derives it. That is the whole point of
the port: the study-day policy stays in Python, the FSRS maths does not.

The previous py-fsrs implementation is preserved for parity runs at
:mod:`fsrs_core.adapters.fsrs.reference_engine` as
``ReferencePyFsrsEngine``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta

from fsrs_core import _native
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import (
    InvalidSchedulerConfig,
    SchedulerEngineError,
    ValidationError,
)
from fsrs_core.kernel.study_calendar import as_utc

MICROS_PER_SECOND = 1_000_000
SECONDS_PER_DAY = 86_400

#: Prefixes of the ``ValueError`` messages ``_native`` raises while *validating a
#: configuration*. They are part of the documented native contract (see
#: ``_native.pyi``) and are the only way to tell a bad configuration apart from a
#: bad card state, which the old adapter did by validating before reviewing.
_CONFIG_ERROR_PREFIXES = (
    "One or more parameters are out of bounds:",
    "Expected 21 parameters",
)


def _steps_us(steps: tuple[timedelta, ...]) -> list[int]:
    """Convert learning/relearning steps to integer microseconds.

    ``py-fsrs`` compares ``timedelta`` objects; the native engine compares plain
    integer microseconds, so the conversion happens exactly once per call and is
    exact: ``timedelta / timedelta`` is a float carrying the whole microsecond
    count, which ``round`` turns into an ``int`` without loss.
    """
    micros = timedelta(microseconds=1)
    return [round(step / micros) for step in steps]


def _is_config_error(exc: ValueError) -> bool:
    return str(exc).startswith(_CONFIG_ERROR_PREFIXES)


class RustFsrsEngine:
    """FSRS-6 engine backed by ``fsrs_core._native``."""

    def validate_config(self, config: SchedulerConfig) -> None:
        try:
            _native.validate_config(
                config.parameters,
                config.desired_retention,
                _steps_us(config.learning_steps),
                _steps_us(config.relearning_steps),
                config.maximum_interval,
            )
        except ValueError as exc:
            raise InvalidSchedulerConfig(str(exc)) from exc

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
    ) -> ReviewOutcome:
        # ``duration_ms`` is recorded in the review log by the caller; FSRS-6 does
        # not use it in any formula, and the state machine has no equivalent input.
        at = as_utc(at_utc)
        try:
            state, step, stability, difficulty, interval_micros = _native.review(
                int(card.state),
                card.step,
                card.stability,
                card.difficulty,
                int(rating),
                elapsed_engine_days,
                config.parameters,
                config.desired_retention,
                _steps_us(config.learning_steps),
                _steps_us(config.relearning_steps),
                config.maximum_interval,
                config.enable_fuzzing if fuzzing is None else fuzzing,
                None,
            )
        except ValueError as exc:
            if _is_config_error(exc):
                raise InvalidSchedulerConfig(str(exc)) from exc
            raise SchedulerEngineError(str(exc)) from exc
        except Exception as exc:  # the native boundary must not leak foreign types
            raise SchedulerEngineError(str(exc)) from exc

        state_after = State(state)
        due_raw = at + timedelta(microseconds=interval_micros)
        # ``//`` on Python ints floors, which is what ``timedelta`` normalisation
        # and Rust's ``div_euclid`` do; the clamp matches the reference adapter.
        interval_seconds = max(0, interval_micros // MICROS_PER_SECOND)
        interval_days = interval_seconds // SECONDS_PER_DAY if state_after is State.REVIEW else 0

        return ReviewOutcome(
            rating=rating,
            state_before=card.state,
            step_before=card.step,
            stability_before=card.stability,
            difficulty_before=card.difficulty,
            state_after=state_after,
            step_after=step,
            stability_after=stability,
            difficulty_after=difficulty,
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
        try:
            return float(
                _native.retrievability(
                    config.parameters,
                    config.desired_retention,
                    card.stability,
                    elapsed_engine_days,
                )
            )
        except ValueError as exc:
            if _is_config_error(exc):
                raise InvalidSchedulerConfig(str(exc)) from exc
            raise SchedulerEngineError(str(exc)) from exc
        except Exception as exc:
            raise SchedulerEngineError(str(exc)) from exc

    def next_interval(
        self,
        stability: float,
        desired_retention: float,
        decay: float,
        maximum_interval: int,
    ) -> int:
        """Pure FSRS interval for an explicit retention and negative decay."""
        try:
            return int(
                _native.next_interval(
                    stability,
                    desired_retention,
                    decay,
                    maximum_interval,
                )
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        except Exception as exc:
            raise SchedulerEngineError(str(exc)) from exc

    def retrievability_at(
        self,
        stability: float,
        elapsed_days: int,
        decay: float,
    ) -> float:
        """Pure retrievability for an explicit negative decay."""
        try:
            return float(
                _native.retrievability_at(
                    stability,
                    elapsed_days,
                    decay,
                )
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        except Exception as exc:
            raise SchedulerEngineError(str(exc)) from exc

    def fuzz_bounds(
        self,
        interval_days: int,
        last_interval_days: int,
        maximum_interval: int,
    ) -> tuple[int, int]:
        """FSRS Helper fuzz bounds, including the previous-interval rule."""
        try:
            low, high = _native.fuzz_bounds(
                interval_days,
                last_interval_days,
                maximum_interval,
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        except Exception as exc:
            raise SchedulerEngineError(str(exc)) from exc
        return int(low), int(high)


#: The name the consumer app imports (see ``docs/plans/api-surface.json``). It is
#: an alias, not a subclass, so ``PyFsrsEngine`` *is* the Rust engine: no
#: accidental dispatch back to py-fsrs is possible.
PyFsrsEngine = RustFsrsEngine
