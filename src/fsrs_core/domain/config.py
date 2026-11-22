"""Scheduler configuration and daily limits."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import timedelta
from hashlib import sha256

from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS
from fsrs_core.kernel.errors import InvalidSchedulerConfig, ValidationError


@dataclass(frozen=True, slots=True)
class SchedulerConfig:
    """The FSRS-6 options that belong to a scheduling preset."""

    parameters: tuple[float, ...] = DEFAULT_FSRS6_PARAMETERS
    desired_retention: float = 0.9
    learning_steps: tuple[timedelta, ...] = (
        timedelta(minutes=1),
        timedelta(minutes=10),
    )
    relearning_steps: tuple[timedelta, ...] = (timedelta(minutes=10),)
    maximum_interval: int = 36500
    enable_fuzzing: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "parameters", tuple(float(p) for p in self.parameters))
        object.__setattr__(self, "learning_steps", tuple(self.learning_steps))
        object.__setattr__(self, "relearning_steps", tuple(self.relearning_steps))

        if len(self.parameters) != 21:
            raise InvalidSchedulerConfig("FSRS-6 requires exactly 21 parameters")
        if not all(math.isfinite(p) for p in self.parameters):
            raise InvalidSchedulerConfig("all FSRS parameters must be finite")
        if not 0 < self.desired_retention < 1:
            raise InvalidSchedulerConfig("desired_retention must be between 0 and 1")
        if any(step <= timedelta(0) for step in self.learning_steps + self.relearning_steps):
            raise InvalidSchedulerConfig("learning and relearning steps must be positive")
        if self.maximum_interval < 1:
            raise InvalidSchedulerConfig("maximum_interval must be at least one day")

    @property
    def parameters_hash(self) -> str:
        """Stable short hash of the 21 weights only."""
        payload = ",".join(f"{p:.17g}" for p in self.parameters)
        return sha256(payload.encode("utf-8")).hexdigest()[:16]

    def with_retention(self, desired_retention: float) -> SchedulerConfig:
        if desired_retention == self.desired_retention:
            return self
        return replace(self, desired_retention=desired_retention)

    def with_fuzzing(self, enable_fuzzing: bool) -> SchedulerConfig:
        return replace(self, enable_fuzzing=enable_fuzzing)


@dataclass(frozen=True, slots=True)
class DailyLimits:
    new_per_day: int = 20
    reviews_per_day: int = 200

    def __post_init__(self) -> None:
        if self.new_per_day < 0:
            raise ValidationError("new_per_day must be non-negative")
        if self.reviews_per_day < 0:
            raise ValidationError("reviews_per_day must be non-negative")
