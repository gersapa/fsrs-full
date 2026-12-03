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
from functools import lru_cache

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
from fsrs_core.ports.planning import PlanningMath

MICROS_PER_SECOND = 1_000_000
SECONDS_PER_DAY = 86_400
ONE_MICROSECOND = timedelta(microseconds=1)

#: Prefixes of the ``ValueError`` messages ``_native`` raises while *validating a
#: configuration*. They are part of the documented native contract (see
#: ``_native.pyi``) and are the only way to tell a bad configuration apart from a
#: bad card state, which the old adapter did by validating before reviewing.
_CONFIG_ERROR_PREFIXES = (
    "One or more parameters are out of bounds:",
    "Expected 21 parameters",
)


@lru_cache(maxsize=256)
def _steps_us(steps: tuple[timedelta, ...]) -> tuple[int, ...]:
    """Convert learning/relearning steps to integer microseconds.

    ``py-fsrs`` compares ``timedelta`` objects; the native engine compares plain
    integer microseconds. The conversion is exact: ``timedelta / timedelta`` is a
    float carrying the whole microsecond count, which ``round`` turns into an
    ``int`` without loss.

    ``SchedulerConfig`` stores steps as tuples, so identical steps reuse the same
    cached conversion even when the config object is new.
    """
    return tuple(round(step / ONE_MICROSECOND) for step in steps)


def _is_config_error(exc: ValueError) -> bool:
    return str(exc).startswith(_CONFIG_ERROR_PREFIXES)


class RustFsrsEngine(PlanningMath):
    """FSRS-6 engine backed by ``fsrs_core._native``.

    Also implements the ``SchedulerEngine`` protocol structurally; inheriting
    ``PlanningMath`` makes mypy enforce the four planning signatures.
    """

    def __init__(self) -> None:
        self._handle_cache: tuple[SchedulerConfig, _native.NativeScheduler] | None = None
        self._handles: dict[SchedulerConfig, _native.NativeScheduler] = {}

    def _handle(self, config: SchedulerConfig) -> _native.NativeScheduler:
        """Return a prevalidated native handle, reusing it for the same config.

        ``EffectiveConfigResolver`` returns the preset's own config object when
        no retention override changes it, so the identity check hits on the
        common path. A small value-keyed cache also covers callers that rebuild
        an equal ``SchedulerConfig``; hashing the frozen config is cheaper than
        revalidating and re-extracting it natively.
        """
        cached = self._handle_cache
        if cached is not None and cached[0] is config:
            return cached[1]
        cached_handle = self._handles.get(config)
        if cached_handle is not None:
            self._handle_cache = (config, cached_handle)
            return cached_handle
        try:
            handle = _native.NativeScheduler(
                config.parameters,
                config.desired_retention,
                _steps_us(config.learning_steps),
                _steps_us(config.relearning_steps),
                config.maximum_interval,
                config.enable_fuzzing,
            )
        except ValueError as exc:
            if _is_config_error(exc):
                raise InvalidSchedulerConfig(str(exc)) from exc
            raise SchedulerEngineError(str(exc)) from exc
        except Exception as exc:  # the native boundary must not leak foreign types
            raise SchedulerEngineError(str(exc)) from exc
        if len(self._handles) >= 8:
            self._handles.clear()
        self._handles[config] = handle
        self._handle_cache = (config, handle)
        return handle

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

    def _outcome(
        self,
        card: Card,
        rating: Rating,
        at: datetime,
        elapsed_study_days: int,
        elapsed_engine_days: int,
        state: int,
        step: int | None,
        stability: float,
        difficulty: float,
        interval_micros: int,
    ) -> ReviewOutcome:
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
        # ``duration_ms`` is recorded in the review log by the caller; FSRS-6 does
        # not use it in any formula, and the state machine has no equivalent input.
        if fuzz_draw is not None and not 0.0 <= fuzz_draw < 1.0:
            raise ValidationError("fuzz_draw must be in [0.0, 1.0)")
        at = as_utc(at_utc)
        handle = self._handle(config)
        try:
            state, step, stability, difficulty, interval_micros = handle.review(
                int(card.state),
                card.step,
                card.stability,
                card.difficulty,
                int(rating),
                elapsed_engine_days,
                config.enable_fuzzing if fuzzing is None else fuzzing,
                fuzz_draw,
            )
        except ValueError as exc:
            if _is_config_error(exc):
                raise InvalidSchedulerConfig(str(exc)) from exc
            raise SchedulerEngineError(str(exc)) from exc
        except Exception as exc:  # the native boundary must not leak foreign types
            raise SchedulerEngineError(str(exc)) from exc

        return self._outcome(
            card,
            rating,
            at,
            elapsed_study_days,
            elapsed_engine_days,
            state,
            step,
            stability,
            difficulty,
            interval_micros,
        )

    def preview(
        self,
        card: Card,
        at_utc: datetime,
        elapsed_study_days: int,
        elapsed_engine_days: int,
        config: SchedulerConfig,
    ) -> Mapping[Rating, ReviewOutcome]:
        at = as_utc(at_utc)
        handle = self._handle(config)
        try:
            rows = handle.preview(
                int(card.state),
                card.step,
                card.stability,
                card.difficulty,
                elapsed_engine_days,
            )
        except ValueError as exc:
            raise SchedulerEngineError(str(exc)) from exc
        except Exception as exc:
            raise SchedulerEngineError(str(exc)) from exc

        return {
            Rating(row[0]): self._outcome(
                card,
                Rating(row[0]),
                at,
                elapsed_study_days,
                elapsed_engine_days,
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
            )
            for row in rows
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
        handle = self._handle(config)
        try:
            return float(handle.retrievability(card.stability, elapsed_engine_days))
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

    def retrievability_at_seconds(
        self,
        stability: float,
        seconds_elapsed: int,
        decay: float,
    ) -> float:
        """Pure retrievability after raw elapsed seconds.

        Raw wall-clock seconds, not study-calendar days; at exact day
        multiples this equals :meth:`retrievability_at` bit for bit.
        """
        try:
            return float(
                _native.retrievability_at_seconds(
                    stability,
                    seconds_elapsed,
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
