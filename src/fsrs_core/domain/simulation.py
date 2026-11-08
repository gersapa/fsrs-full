"""Simulation, forecast and retention-experiment value objects.

Two engines share this vocabulary:

* the *schedule* engine, which drives :class:`SchedulerEngine` day by day and
  therefore honours learning steps, study days and daily limits;
* the *upstream* engine, which wraps ``fsrs 6.6.2``'s aggregate simulator.

Every result states which one produced it. The two are never averaged: their
assumptions differ (the upstream simulator has no timezone, DST or exact step
delays), so a single blended number would be misleading.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta

from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS
from fsrs_core.kernel.errors import ValidationError
from fsrs_core.kernel.study_day import StudyDay

# Defaults copied from ``fsrs 6.6.2`` ``SimulatorConfig``. They describe a
# typical Anki learner and keep a forecast meaningful before the user has
# calibrated a profile from their own review history.
DEFAULT_FIRST_RATING_PROB: tuple[float, float, float, float] = (0.24, 0.094, 0.495, 0.171)
DEFAULT_REVIEW_RATING_PROB: tuple[float, float, float] = (0.224, 0.631, 0.145)
DEFAULT_LEARNING_STEP_TRANSITIONS: tuple[tuple[float, float, float, float], ...] = (
    (0.3686, 0.0628, 0.5108, 0.0577),
    (0.0442, 0.4553, 0.4457, 0.0549),
    (0.0519, 0.047, 0.8462, 0.055),
)
DEFAULT_RELEARNING_STEP_TRANSITIONS: tuple[tuple[float, float, float, float], ...] = (
    (0.2157, 0.0643, 0.6595, 0.0604),
    (0.05, 0.4638, 0.4475, 0.0387),
    (0.1057, 0.1434, 0.7266, 0.0244),
)
DEFAULT_STATE_RATING_COSTS: tuple[tuple[float, float, float, float], ...] = (
    (19.58, 18.79, 13.78, 10.71),
    (19.38, 17.59, 12.38, 8.94),
    (16.44, 15.25, 12.32, 8.03),
)

MAX_SIMULATION_DECK_SIZE = 200_000
MAX_SIMULATION_LEARN_SPAN = 36_500
MAX_SIMULATION_STEPS = 5

FORECAST_METHODS = frozenset({"schedule", "upstream", "both"})
RATING_MODES = frozenset({"good", "profile"})


def _require_finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise ValidationError(f"{name} must be finite")
    return float(value)


def _check_prob_row(row: tuple[float, ...], length: int, name: str) -> None:
    if len(row) != length:
        raise ValidationError(f"{name} must have {length} values")
    total = 0.0
    for value in row:
        number = _require_finite(value, name)
        if number < 0:
            raise ValidationError(f"{name} values must be non-negative")
        total += number
    if total <= 0:
        raise ValidationError(f"{name} must contain at least one positive value")


def _check_matrix(
    rows: tuple[tuple[float, ...], ...],
    rows_count: int,
    columns: int,
    name: str,
) -> None:
    if len(rows) != rows_count:
        raise ValidationError(f"{name} must have {rows_count} rows")
    for index, row in enumerate(rows):
        _check_prob_row(tuple(row), columns, f"{name}[{index}]")


@dataclass(frozen=True, slots=True)
class SimulationProfile:
    """Learner behaviour used by the realistic forecast mode.

    Costs are seconds per review, indexed by ``(state, rating - 1)`` where the
    state rows are learning, review and relearning.
    """

    first_rating_prob: tuple[float, ...] = DEFAULT_FIRST_RATING_PROB
    review_rating_prob: tuple[float, ...] = DEFAULT_REVIEW_RATING_PROB
    learning_step_transitions: tuple[tuple[float, ...], ...] = (
        DEFAULT_LEARNING_STEP_TRANSITIONS
    )
    relearning_step_transitions: tuple[tuple[float, ...], ...] = (
        DEFAULT_RELEARNING_STEP_TRANSITIONS
    )
    state_rating_costs: tuple[tuple[float, ...], ...] = DEFAULT_STATE_RATING_COSTS
    learning_step_count: int = 2
    relearning_step_count: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "first_rating_prob", tuple(self.first_rating_prob))
        object.__setattr__(self, "review_rating_prob", tuple(self.review_rating_prob))
        object.__setattr__(
            self,
            "learning_step_transitions",
            tuple(tuple(row) for row in self.learning_step_transitions),
        )
        object.__setattr__(
            self,
            "relearning_step_transitions",
            tuple(tuple(row) for row in self.relearning_step_transitions),
        )
        object.__setattr__(
            self,
            "state_rating_costs",
            tuple(tuple(row) for row in self.state_rating_costs),
        )
        _check_prob_row(self.first_rating_prob, 4, "first_rating_prob")
        _check_prob_row(self.review_rating_prob, 3, "review_rating_prob")
        _check_matrix(
            self.learning_step_transitions, 3, 4, "learning_step_transitions"
        )
        _check_matrix(
            self.relearning_step_transitions, 3, 4, "relearning_step_transitions"
        )
        _check_matrix(self.state_rating_costs, 3, 4, "state_rating_costs")
        if not 0 <= self.learning_step_count <= MAX_SIMULATION_STEPS:
            raise ValidationError(
                f"learning_step_count must be between 0 and {MAX_SIMULATION_STEPS}"
            )
        if not 0 <= self.relearning_step_count <= MAX_SIMULATION_STEPS:
            raise ValidationError(
                f"relearning_step_count must be between 0 and {MAX_SIMULATION_STEPS}"
            )


@dataclass(frozen=True, slots=True)
class SimulationLimits:
    """Deck-level limits for the upstream aggregate simulator."""

    deck_size: int
    learn_span_days: int = 365
    max_cost_per_day_seconds: float = 1800.0
    maximum_interval_days: int = 36_500
    learn_limit_per_day: int | None = None
    review_limit_per_day: int | None = None
    new_cards_ignore_review_limit: bool = True
    suspend_after_lapses: int | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.deck_size <= MAX_SIMULATION_DECK_SIZE:
            raise ValidationError(
                f"deck_size must be between 1 and {MAX_SIMULATION_DECK_SIZE}"
            )
        if not 1 <= self.learn_span_days <= MAX_SIMULATION_LEARN_SPAN:
            raise ValidationError(
                f"learn_span_days must be between 1 and {MAX_SIMULATION_LEARN_SPAN}"
            )
        if not math.isfinite(self.max_cost_per_day_seconds) or (
            self.max_cost_per_day_seconds <= 0
        ):
            raise ValidationError("max_cost_per_day_seconds must be positive")
        if self.maximum_interval_days < 1:
            raise ValidationError("maximum_interval_days must be at least one")
        if self.learn_limit_per_day is not None and self.learn_limit_per_day < 0:
            raise ValidationError("learn_limit_per_day must be non-negative")
        if self.review_limit_per_day is not None and self.review_limit_per_day < 0:
            raise ValidationError("review_limit_per_day must be non-negative")
        if self.suspend_after_lapses is not None and self.suspend_after_lapses < 1:
            raise ValidationError("suspend_after_lapses must be positive when set")


@dataclass(frozen=True, slots=True)
class SimulatedCard:
    """A card as the upstream simulator sees it: day indices are floats."""

    stability: float
    difficulty: float
    last_date: float
    due: float
    interval: float
    lapses: int = 0
    desired_retention: float = 0.9

    def __post_init__(self) -> None:
        if not math.isfinite(self.stability) or self.stability < 0:
            raise ValidationError("stability must be finite and non-negative")
        if not 1.0 <= self.difficulty <= 10.0:
            raise ValidationError("difficulty must be between 1 and 10")
        for name in ("last_date", "due", "interval"):
            if not math.isfinite(float(getattr(self, name))):
                raise ValidationError(f"{name} must be finite")
        if self.lapses < 0:
            raise ValidationError("lapses must be non-negative")
        if not 0 < self.desired_retention < 1:
            raise ValidationError("desired_retention must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class SimulationRequest:
    """Input for one upstream simulation run."""

    parameters: tuple[float, ...]
    desired_retention: float
    profile: SimulationProfile
    limits: SimulationLimits
    seed: int | None = 42
    existing_cards: tuple[SimulatedCard, ...] = ()

    def __post_init__(self) -> None:
        if len(self.parameters) != 21:
            raise ValidationError("FSRS-6 requires exactly 21 parameters")
        if not all(math.isfinite(float(value)) for value in self.parameters):
            raise ValidationError("all FSRS parameters must be finite")
        if not 0 < self.desired_retention < 1:
            raise ValidationError("desired_retention must be between 0 and 1")
        if len(self.existing_cards) > self.limits.deck_size:
            raise ValidationError("existing_cards cannot exceed deck_size")


@dataclass(frozen=True, slots=True)
class SimulationDay:
    day: int
    memorized: float
    reviews: int
    learn: int
    new_introduced: int
    introduced_total: int
    seconds: float
    correct: int


@dataclass(frozen=True, slots=True)
class SimulationSeries:
    days: tuple[SimulationDay, ...]
    average_desired_retention: float | None
    final_cards: tuple[SimulatedCard, ...] = ()
    method: str = "upstream"


@dataclass(frozen=True, slots=True)
class WhatIfScenario:
    """Optional overrides for one forecast. ``None`` means "keep the preset"."""

    label: str = "baseline"
    desired_retention: float | None = None
    new_per_day: int | None = None
    reviews_per_day: int | None = None
    maximum_interval_days: int | None = None
    learning_steps: tuple[timedelta, ...] | None = None
    relearning_steps: tuple[timedelta, ...] | None = None
    enable_fuzzing: bool | None = None

    def __post_init__(self) -> None:
        if not self.label.strip():
            raise ValidationError("scenario label must not be empty")
        if self.desired_retention is not None and not 0 < self.desired_retention < 1:
            raise ValidationError("desired_retention must be between 0 and 1")
        if self.new_per_day is not None and self.new_per_day < 0:
            raise ValidationError("new_per_day must be non-negative")
        if self.reviews_per_day is not None and self.reviews_per_day < 0:
            raise ValidationError("reviews_per_day must be non-negative")
        if self.maximum_interval_days is not None and self.maximum_interval_days < 1:
            raise ValidationError("maximum_interval_days must be at least one")
        for name, steps in (
            ("learning_steps", self.learning_steps),
            ("relearning_steps", self.relearning_steps),
        ):
            if steps is not None and any(step <= timedelta(0) for step in steps):
                raise ValidationError(f"{name} must be positive")


@dataclass(frozen=True, slots=True)
class ForecastRequest:
    horizon_days: int = 30
    scenario: WhatIfScenario | None = None
    method: str = "schedule"
    ratings: str = "good"
    seed: int | None = 42
    replicates: int = 1
    profile: SimulationProfile | None = None
    review_hour_local: int | None = None
    max_reviews_per_day: int | None = None
    max_seconds_per_day: float | None = None
    include_new_cards: bool = True

    def __post_init__(self) -> None:
        if self.horizon_days < 1:
            raise ValidationError("horizon_days must be at least one")
        if self.method not in FORECAST_METHODS:
            raise ValidationError(
                f"method must be one of {sorted(FORECAST_METHODS)}, got {self.method!r}"
            )
        if self.ratings not in RATING_MODES:
            raise ValidationError(
                f"ratings must be one of {sorted(RATING_MODES)}, got {self.ratings!r}"
            )
        if self.replicates < 1:
            raise ValidationError("replicates must be at least one")
        if self.ratings == "profile" and self.profile is None:
            object.__setattr__(self, "profile", SimulationProfile())
        if self.review_hour_local is not None and not 0 <= self.review_hour_local <= 23:
            raise ValidationError("review_hour_local must be between 0 and 23")
        if self.max_reviews_per_day is not None and self.max_reviews_per_day < 0:
            raise ValidationError("max_reviews_per_day must be non-negative")
        if self.max_seconds_per_day is not None and self.max_seconds_per_day < 0:
            raise ValidationError("max_seconds_per_day must be non-negative")


@dataclass(frozen=True, slots=True)
class ForecastAssumptions:
    method: str
    ratings: str
    seed: int | None
    replicates: int
    review_hour_local: int
    fuzzing: bool
    daily_limits: bool
    new_card_order: str
    timezone_aware: bool
    upstream_ignores_limits: bool = False
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProjectedDay:
    study_day: StudyDay
    new_introduced: int
    learning_reviews: int
    review_reviews: int
    total_reviews: int
    estimated_seconds: float
    overdue_reviews: int
    overloaded: bool


@dataclass(frozen=True, slots=True)
class WorkloadForecast:
    days: tuple[ProjectedDay, ...]
    horizon_days: int
    assumptions: ForecastAssumptions
    static_forecast: tuple[tuple[StudyDay, int], ...]
    total_reviews: int
    mean_reviews_per_day: float
    peak_reviews_per_day: int
    total_seconds: float
    overloaded_days: tuple[StudyDay, ...]
    truncated: bool
    backlog_at_end: int
    pending_new_at_end: int
    schedule_length_days: int | None
    measured_retention: float | None = None


@dataclass(frozen=True, slots=True)
class HybridForecast:
    schedule: WorkloadForecast
    upstream: WorkloadForecast
    divergence: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class RetentionConstraint:
    max_reviews_per_day: int | None = None
    max_seconds_per_day: float | None = None

    def __post_init__(self) -> None:
        if self.max_reviews_per_day is not None and self.max_reviews_per_day < 0:
            raise ValidationError("max_reviews_per_day must be non-negative")
        if self.max_seconds_per_day is not None and self.max_seconds_per_day < 0:
            raise ValidationError("max_seconds_per_day must be non-negative")


@dataclass(frozen=True, slots=True)
class RetentionWorkloadPoint:
    retention: float
    mean_reviews_per_day: float
    peak_reviews_per_day: int
    total_reviews: int
    total_seconds: float
    seconds_per_memorized_card: float | None = None
    measured_retention: float | None = None
    feasible: bool = True

    def __post_init__(self) -> None:
        if not 0 < self.retention < 1:
            raise ValidationError("retention must be between 0 and 1")
        if self.mean_reviews_per_day < 0 or self.peak_reviews_per_day < 0:
            raise ValidationError("review counts must be non-negative")
        if self.total_reviews < 0 or self.total_seconds < 0:
            raise ValidationError("totals must be non-negative")


@dataclass(frozen=True, slots=True)
class RetentionRecommendation:
    retention: float
    method: str
    feasible: bool
    constraint: RetentionConstraint | None = None
    official_optimum: float | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RetentionComparison:
    points: tuple[RetentionWorkloadPoint, ...]
    recommended: RetentionRecommendation
    official_optimum: float | None = None
    horizon_days: int = 365


@dataclass(frozen=True, slots=True)
class ScenarioOutcome:
    label: str
    scenario: WhatIfScenario
    schedule_length_days: int | None
    total_reviews: int
    mean_reviews_per_day: float
    peak_reviews_per_day: int
    total_seconds: float
    measured_retention: float | None
    truncated: bool
    overloaded_days: int


@dataclass(frozen=True, slots=True)
class ScenarioComparison:
    baseline: ScenarioOutcome | None
    outcomes: tuple[ScenarioOutcome, ...]


@dataclass(frozen=True, slots=True)
class SyntheticHistoryRequest:
    card_count: int = 500
    horizon_days: int = 365
    scenario: WhatIfScenario | None = None
    seed: int = 42
    ratings: str = "profile"
    starting_state: str = "new"
    parameters: tuple[float, ...] = DEFAULT_FSRS6_PARAMETERS
    desired_retention: float = 0.9
    timezone: str = "UTC"
    day_start_hour: int = 0

    def __post_init__(self) -> None:
        if self.card_count < 1:
            raise ValidationError("card_count must be at least one")
        if self.horizon_days < 1:
            raise ValidationError("horizon_days must be at least one")
        if self.ratings not in RATING_MODES:
            raise ValidationError("ratings must be 'good' or 'profile'")
        if self.starting_state not in {"new", "mixed"}:
            raise ValidationError("starting_state must be 'new' or 'mixed'")
        if len(self.parameters) != 21:
            raise ValidationError("FSRS-6 requires exactly 21 parameters")
        if not 0 < self.desired_retention < 1:
            raise ValidationError("desired_retention must be between 0 and 1")
        if not 0 <= self.day_start_hour <= 23:
            raise ValidationError("day_start_hour must be between 0 and 23")


@dataclass(frozen=True, slots=True)
class SyntheticHistory:
    cards: tuple[Card, ...]
    logs: tuple[ReviewLog, ...]
    seed: int
    scenario: WhatIfScenario | None
    parameters: tuple[float, ...]
    scheduler: SchedulerConfig
    review_count: int
    card_count: int
    long_term_review_count: int
