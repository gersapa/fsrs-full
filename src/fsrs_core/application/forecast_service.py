"""Schedule-accurate workload forecasting and retention experiments.

The forecast drives the real :class:`SchedulerEngine` one study day at a time.
That is deliberately slower than the upstream aggregate simulator, and it is
the only way to honour learning/relearning steps, study days, DST and the daily
limits the product actually enforces.

Nothing here writes: forecasts are read-only projections.
"""

from __future__ import annotations

import heapq
import random
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from uuid import UUID

from fsrs_core.application.due_policy import apply_due_policy
from fsrs_core.application.effective_config import EffectiveConfigResolver
from fsrs_core.application.elapsed import elapsed_days
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import DailyLimits, SchedulerConfig
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.domain.overrides import RetentionSource
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.settings import UserSettings
from fsrs_core.domain.simulation import (
    ForecastAssumptions,
    ForecastRequest,
    HybridForecast,
    ProjectedDay,
    RetentionComparison,
    RetentionConstraint,
    RetentionRecommendation,
    RetentionWorkloadPoint,
    ScenarioComparison,
    ScenarioOutcome,
    SimulatedCard,
    SimulationLimits,
    SimulationProfile,
    SimulationRequest,
    SimulationSeries,
    SyntheticHistory,
    SyntheticHistoryRequest,
    WhatIfScenario,
    WorkloadForecast,
)
from fsrs_core.kernel.clock import Clock
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import (
    PresetNotFound,
    SettingsNotFound,
    SimulationError,
    ValidationError,
)
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_calendar import StudyCalendar
from fsrs_core.kernel.study_day import StudyDay
from fsrs_core.ports.scheduler_engine import SchedulerEngine
from fsrs_core.ports.simulation import SimulationEngine
from fsrs_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

_PAGE_SIZE = 10_000
_MAX_EVENTS_PER_DAY = 50_000
_REVIEWED_STATES = (State.LEARNING, State.REVIEW, State.RELEARNING)
_STEP_STATES = (State.LEARNING, State.RELEARNING)
_DEFAULT_RETENTIONS = tuple(0.70 + 0.025 * index for index in range(11))
_DEFAULT_HISTORY_START = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class _WorkingCard:
    card: Card
    preset: SchedulingPreset
    last_rating: Rating | None = None


@dataclass(slots=True)
class _DayCounts:
    new_introduced: int = 0
    learning_reviews: int = 0
    review_reviews: int = 0
    correct_reviews: int = 0
    seconds: float = 0.0
    overdue_reviews: int = 0
    overloaded: bool = False

    @property
    def total_reviews(self) -> int:
        return self.new_introduced + self.learning_reviews + self.review_reviews


@dataclass(frozen=True, slots=True)
class _ReviewStep:
    item: _WorkingCard
    card_before: Card
    rating: Rating
    state_before: State
    outcome: ReviewOutcome
    at: datetime
    study_days: int
    engine_days: int
    scheduler: SchedulerConfig
    duration_ms: int


@dataclass(frozen=True, slots=True)
class _RunResult:
    days: tuple[_DayCounts, ...]
    backlog_at_end: int
    pending_new_at_end: int
    measured_retention: float | None
    cards: tuple[Card, ...] = ()

    @property
    def truncated(self) -> bool:
        return self.backlog_at_end > 0 or self.pending_new_at_end > 0


def _weighted(rng: random.Random, values: Sequence[Rating], weights: Sequence[float]) -> Rating:
    """Draw one value from an unnormalised weight row."""
    total = sum(weights)
    if total <= 0:
        return values[-1]
    point = rng.random() * total
    cumulative = 0.0
    for value, weight in zip(values, weights, strict=True):
        cumulative += weight
        if point < cumulative:
            return value
    return values[-1]


def _cost_row(state: State) -> int:
    if state is State.RELEARNING:
        return 2
    if state is State.REVIEW:
        return 1
    return 0


class ForecastService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        engine: SchedulerEngine,
        clock: Clock,
        resolver: EffectiveConfigResolver | None = None,
        simulation_engine: SimulationEngine | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._engine = engine
        self._clock = clock
        self._resolver = resolver or EffectiveConfigResolver()
        self._simulation_engine = simulation_engine

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #

    def _load_presets(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        preset_ids: Collection[PresetId] | None,
    ) -> dict[PresetId, SchedulingPreset]:
        presets = tuple(uow.presets.list_for_user(user_id))
        selected = [
            preset
            for preset in presets
            if preset_ids is None or preset.id in set(preset_ids)
        ]
        if not selected:
            raise ValidationError("no scheduling presets found for this user")
        return {preset.id: preset for preset in selected}

    def _load_due(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        preset_id: PresetId,
        horizon_end: datetime,
    ) -> list[Card]:
        cards: list[Card] = []
        after: tuple[datetime, CardId] | None = None
        while True:
            page = uow.cards.list_due_cards(
                user_id,
                now_utc=horizon_end,
                states=_REVIEWED_STATES,
                preset_id=preset_id,
                limit=_PAGE_SIZE,
                after=after,
            )
            cards.extend(page)
            if len(page) < _PAGE_SIZE:
                return cards
            last = page[-1]
            after = (last.due, last.id)

    def _load_new(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        preset_id: PresetId,
        limit: int,
    ) -> list[Card]:
        if limit <= 0:
            return []
        cards: list[Card] = []
        after: tuple[datetime, CardId] | None = None
        while len(cards) < limit:
            remaining = min(_PAGE_SIZE, limit - len(cards))
            page = uow.cards.list_new_cards(
                user_id,
                preset_id=preset_id,
                limit=remaining,
                after=after,
            )
            cards.extend(page)
            if len(page) < remaining:
                return cards
            last = page[-1]
            after = (last.created_at, last.id)
        return cards

    def _load_context(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        preset_ids: Collection[PresetId] | None,
        horizon_end: datetime,
        *,
        include_new: bool,
        new_cap: int,
    ) -> tuple[UserSettings, dict[PresetId, SchedulingPreset], list[Card], list[Card]]:
        settings = uow.settings.get(user_id)
        if settings is None:
            raise SettingsNotFound(user_id)
        presets = self._load_presets(uow, user_id, preset_ids)

        reviewed: list[Card] = []
        for preset_id in presets:
            reviewed.extend(self._load_due(uow, user_id, preset_id, horizon_end))

        new_cards: list[Card] = []
        if include_new and new_cap > 0:
            for preset_id in presets:
                new_cards.extend(self._load_new(uow, user_id, preset_id, new_cap))
        return settings, presets, reviewed, new_cards

    def _load_all(
        self,
        user_id: UserId,
        request: ForecastRequest,
        preset_ids: Collection[PresetId] | None,
    ) -> tuple[
        UserSettings,
        dict[PresetId, SchedulingPreset],
        list[Card],
        list[Card],
        StudyCalendar,
        StudyDay,
        StudyDay,
    ]:
        now = self._clock.now_utc()
        with self._uow_factory() as uow:
            settings = uow.settings.get(user_id)
            if settings is None:
                raise SettingsNotFound(user_id)
            calendar = settings.calendar
            start_day = calendar.study_day(now)
            last_day = start_day.add_days(request.horizon_days - 1)
            horizon_end = calendar.day_end(last_day)
            presets = self._load_presets(uow, user_id, preset_ids)
            _settings, _presets, reviewed, new_cards = self._load_context(
                uow,
                user_id,
                preset_ids,
                horizon_end,
                include_new=request.include_new_cards,
                new_cap=self._new_cap(presets, request),
            )
        return settings, presets, reviewed, new_cards, calendar, start_day, last_day

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def forecast(
        self,
        user_id: UserId,
        request: ForecastRequest | None = None,
        *,
        preset_ids: Collection[PresetId] | None = None,
    ) -> WorkloadForecast:
        request = request or ForecastRequest()
        settings, presets, reviewed, new_cards, calendar, start_day, last_day = (
            self._load_all(user_id, request, preset_ids)
        )

        runs = [
            self._run_schedule(
                presets=presets,
                reviewed=reviewed,
                new_cards=new_cards,
                calendar=calendar,
                start_day=start_day,
                request=request,
                seed=None
                if request.seed is None
                else request.seed + replicate,
            )
            for replicate in range(request.replicates)
        ]

        days = self._average_days(runs, start_day, request.horizon_days)
        total_reviews = sum(day.total_reviews for day in days)
        total_seconds = sum(day.estimated_seconds for day in days)
        peak = max((day.total_reviews for day in days), default=0)
        overloaded_days = tuple(day.study_day for day in days if day.overloaded)
        backlog = round(sum(run.backlog_at_end for run in runs) / len(runs))
        pending = round(sum(run.pending_new_at_end for run in runs) / len(runs))
        truncated = any(run.truncated for run in runs)
        measured = [
            run.measured_retention
            for run in runs
            if run.measured_retention is not None
        ]
        measured_retention = (
            sum(measured) / len(measured) if measured else None
        )

        review_hour = (
            request.review_hour_local
            if request.review_hour_local is not None
            else settings.day_start_hour
        )
        notes: list[str] = []
        if request.ratings == "profile" and request.replicates == 1:
            notes.append("single sample; increase replicates for a range")
        if request.scenario is not None and request.scenario.enable_fuzzing:
            notes.append("fuzzing disabled for reproducible output")
        assumptions = ForecastAssumptions(
            method="schedule",
            ratings=request.ratings,
            seed=request.seed,
            replicates=request.replicates,
            review_hour_local=review_hour,
            fuzzing=False,
            daily_limits=True,
            new_card_order="created_at_then_id",
            timezone_aware=True,
            notes=tuple(notes),
        )

        schedule_length: int | None
        if truncated:
            schedule_length = None
        else:
            last = -1
            for index, day in enumerate(days):
                if day.total_reviews:
                    last = index
            schedule_length = last + 1

        return WorkloadForecast(
            days=days,
            horizon_days=request.horizon_days,
            assumptions=assumptions,
            static_forecast=self._static_forecast(
                reviewed, calendar, start_day, last_day
            ),
            total_reviews=total_reviews,
            mean_reviews_per_day=total_reviews / request.horizon_days,
            peak_reviews_per_day=peak,
            total_seconds=total_seconds,
            overloaded_days=overloaded_days,
            truncated=truncated,
            backlog_at_end=backlog,
            pending_new_at_end=pending,
            schedule_length_days=schedule_length,
            measured_retention=measured_retention,
        )

    def forecast_upstream(
        self,
        user_id: UserId,
        request: ForecastRequest | None = None,
        *,
        preset_ids: Collection[PresetId] | None = None,
    ) -> WorkloadForecast:
        request = request or ForecastRequest()
        if self._simulation_engine is None:
            raise ValidationError("no simulation engine is configured")
        (
            simulation,
            settings,
            reviewed,
            start_day,
            last_day,
            limits,
            planned_new,
        ) = self._upstream_request(user_id, request, preset_ids)
        series = self._simulation_engine.simulate(simulation)
        return self._forecast_from_series(
            series,
            request,
            settings,
            reviewed,
            start_day,
            last_day,
            limits,
            planned_new,
        )

    def forecast_hybrid(
        self,
        user_id: UserId,
        request: ForecastRequest | None = None,
        *,
        preset_ids: Collection[PresetId] | None = None,
    ) -> HybridForecast:
        request = request or ForecastRequest()
        schedule = self.forecast(user_id, request, preset_ids=preset_ids)
        upstream = self.forecast_upstream(user_id, request, preset_ids=preset_ids)
        divergence = {
            "mean_reviews_per_day": (
                upstream.mean_reviews_per_day - schedule.mean_reviews_per_day
            ),
            "peak_reviews_per_day": float(
                upstream.peak_reviews_per_day - schedule.peak_reviews_per_day
            ),
            "total_reviews": float(upstream.total_reviews - schedule.total_reviews),
            "total_seconds": upstream.total_seconds - schedule.total_seconds,
        }
        return HybridForecast(
            schedule=schedule, upstream=upstream, divergence=divergence
        )

    def _upstream_request(
        self,
        user_id: UserId,
        request: ForecastRequest,
        preset_ids: Collection[PresetId] | None,
    ) -> tuple[
        SimulationRequest,
        UserSettings,
        list[Card],
        StudyDay,
        StudyDay,
        SimulationLimits,
        int,
    ]:
        settings, presets, reviewed, new_cards, calendar, start_day, last_day = (
            self._load_all(user_id, request, preset_ids)
        )
        first = next(iter(presets.values()))
        scenario = request.scenario
        retention = (
            scenario.desired_retention
            if scenario is not None and scenario.desired_retention is not None
            else first.scheduler.desired_retention
        )
        total_new_limit = sum(
            self._new_limit(preset, scenario) for preset in presets.values()
        )
        total_review_limit = sum(
            self._review_limit(preset, scenario) for preset in presets.values()
        )
        include_new = (
            request.include_new_cards
            and total_new_limit > 0
            and bool(new_cards)
        )
        planned_new = len(new_cards) if include_new else 0
        deck_size = len(reviewed) + planned_new
        learn_limit: int | None = total_new_limit if include_new else None
        if deck_size == 0:
            # Upstream rejects deck_size 0. A one-card deck that may never be
            # introduced yields an empty series and no phantom introduction.
            deck_size = 1
            learn_limit = 0
        limits = SimulationLimits(
            deck_size=deck_size,
            learn_span_days=request.horizon_days,
            max_cost_per_day_seconds=(
                request.max_seconds_per_day
                if request.max_seconds_per_day is not None
                else 1800.0
            ),
            maximum_interval_days=(
                scenario.maximum_interval_days
                if scenario is not None
                and scenario.maximum_interval_days is not None
                else first.scheduler.maximum_interval
            ),
            learn_limit_per_day=learn_limit,
            review_limit_per_day=total_review_limit,
            new_cards_ignore_review_limit=True,
            suspend_after_lapses=None,
        )
        cards: list[SimulatedCard] = []
        for card in reviewed:
            preset = presets.get(card.preset_id)
            if (
                preset is None
                or card.stability is None
                or card.difficulty is None
                or card.last_review is None
            ):
                continue
            last_day = calendar.study_day(card.last_review)
            due_day = calendar.study_day(card.due)
            last_date = float(start_day.days_until(last_day))
            due = float(start_day.days_until(due_day))
            card_retention = (
                retention
                if scenario is not None and scenario.desired_retention is not None
                else self._resolver.resolve(preset, card, None).desired_retention
            )
            cards.append(
                SimulatedCard(
                    stability=card.stability,
                    difficulty=card.difficulty,
                    last_date=last_date,
                    due=due,
                    interval=max(0.0, due - last_date),
                    lapses=card.lapses,
                    desired_retention=card_retention,
                )
            )
        simulation = SimulationRequest(
            parameters=tuple(first.scheduler.parameters),
            desired_retention=retention,
            profile=request.profile or SimulationProfile(),
            limits=limits,
            seed=request.seed,
            existing_cards=tuple(cards),
        )
        return (
            simulation,
            settings,
            reviewed,
            start_day,
            last_day,
            limits,
            planned_new,
        )

    def _forecast_from_series(
        self,
        series: SimulationSeries,
        request: ForecastRequest,
        settings: UserSettings,
        reviewed: Sequence[Card],
        start_day: StudyDay,
        last_day: StudyDay,
        limits: SimulationLimits,
        planned_new: int,
    ) -> WorkloadForecast:
        days: list[ProjectedDay] = []
        for item in series.days:
            total = item.new_introduced + item.reviews
            overloaded = False
            if request.max_reviews_per_day is not None:
                overloaded = total > request.max_reviews_per_day
            if request.max_seconds_per_day is not None:
                overloaded = overloaded or (
                    item.seconds > request.max_seconds_per_day
                )
            if (
                limits.review_limit_per_day is not None
                and item.reviews >= limits.review_limit_per_day
            ):
                overloaded = True
            days.append(
                ProjectedDay(
                    study_day=start_day.add_days(item.day),
                    new_introduced=item.new_introduced,
                    learning_reviews=0,
                    review_reviews=item.reviews,
                    total_reviews=total,
                    estimated_seconds=item.seconds,
                    overdue_reviews=0,
                    overloaded=overloaded,
                )
            )

        total_reviews = sum(day.total_reviews for day in days)
        total_seconds = sum(day.estimated_seconds for day in days)
        peak = max((day.total_reviews for day in days), default=0)
        overloaded_days = tuple(day.study_day for day in days if day.overloaded)
        introduced_new_total = sum(item.new_introduced for item in series.days)
        pending_new = max(0, planned_new - introduced_new_total)
        truncated = pending_new > 0 or bool(days and days[-1].total_reviews)
        schedule_length: int | None
        if truncated:
            schedule_length = None
        else:
            last = -1
            for index, day in enumerate(days):
                if day.total_reviews:
                    last = index
            schedule_length = last + 1
        measured = (
            sum(item.correct for item in series.days)
            / sum(item.reviews for item in series.days)
            if sum(item.reviews for item in series.days)
            else None
        )
        notes: list[str] = [
            "upstream simulator has no timezone, DST or real learning-step delays",
        ]
        if settings.timezone != "UTC" or settings.day_start_hour != 0:
            notes.append(
                "upstream uses whole days; use method=schedule for calendar-accurate results"
            )
        if request.ratings == "good":
            notes.append(
                "upstream always samples from its profile; ratings=good is not applied"
            )
        assumptions = ForecastAssumptions(
            method="upstream",
            ratings="profile",
            seed=request.seed,
            replicates=1,
            review_hour_local=0,
            fuzzing=True,
            daily_limits=True,
            new_card_order="upstream_priority",
            timezone_aware=False,
            upstream_ignores_limits=False,
            notes=tuple(notes),
        )
        return WorkloadForecast(
            days=tuple(days),
            horizon_days=request.horizon_days,
            assumptions=assumptions,
            static_forecast=self._static_forecast(
                reviewed, settings.calendar, start_day, last_day
            ),
            total_reviews=total_reviews,
            mean_reviews_per_day=total_reviews / request.horizon_days,
            peak_reviews_per_day=peak,
            total_seconds=total_seconds,
            overloaded_days=overloaded_days,
            truncated=truncated,
            backlog_at_end=0,
            pending_new_at_end=pending_new,
            schedule_length_days=schedule_length,
            measured_retention=measured,
        )

    def compare_scenarios(
        self,
        user_id: UserId,
        scenarios: Sequence[WhatIfScenario],
        *,
        horizon_days: int = 365,
        ratings: str = "profile",
        seed: int = 42,
        replicates: int = 1,
        preset_ids: Collection[PresetId] | None = None,
    ) -> ScenarioComparison:
        if not scenarios:
            raise ValidationError("at least one scenario is required")
        outcomes: list[ScenarioOutcome] = []
        baseline: ScenarioOutcome | None = None
        for scenario in scenarios:
            request = ForecastRequest(
                horizon_days=horizon_days,
                scenario=scenario,
                ratings=ratings,
                seed=seed,
                replicates=replicates,
            )
            forecast = self.forecast(user_id, request, preset_ids=preset_ids)
            outcome = self._outcome(scenario, forecast)
            outcomes.append(outcome)
            if scenario.label == "baseline" and baseline is None:
                baseline = outcome
        return ScenarioComparison(baseline=baseline, outcomes=tuple(outcomes))

    def compare_retentions(
        self,
        user_id: UserId,
        *,
        retentions: Sequence[float] | None = None,
        horizon_days: int = 365,
        constraint: RetentionConstraint | None = None,
        ratings: str = "profile",
        seed: int = 42,
        replicates: int = 1,
        preset_ids: Collection[PresetId] | None = None,
        method: str = "auto",
    ) -> RetentionComparison:
        values = tuple(retentions or _DEFAULT_RETENTIONS)
        if not values:
            raise ValidationError("at least one retention value is required")
        points: list[RetentionWorkloadPoint] = []
        for retention in values:
            scenario = WhatIfScenario(
                label=f"retention-{retention:.3f}",
                desired_retention=retention,
            )
            request = ForecastRequest(
                horizon_days=horizon_days,
                scenario=scenario,
                ratings=ratings,
                seed=seed,
                replicates=replicates,
            )
            forecast = self.forecast(user_id, request, preset_ids=preset_ids)
            feasible = not forecast.truncated and self._within_constraint(
                forecast, constraint
            )
            points.append(
                RetentionWorkloadPoint(
                    retention=retention,
                    mean_reviews_per_day=forecast.mean_reviews_per_day,
                    peak_reviews_per_day=forecast.peak_reviews_per_day,
                    total_reviews=forecast.total_reviews,
                    total_seconds=forecast.total_seconds,
                    measured_retention=forecast.measured_retention,
                    feasible=feasible,
                )
            )
        official = self._official_optimum(
            user_id, horizon_days, seed, method, preset_ids
        )
        recommended = self._recommend(points, constraint)
        if official is not None:
            recommended = replace(recommended, official_optimum=official)
        return RetentionComparison(
            points=tuple(points),
            recommended=recommended,
            official_optimum=official,
            horizon_days=horizon_days,
        )

    def recommend_retention(
        self,
        user_id: UserId,
        *,
        retentions: Sequence[float] | None = None,
        horizon_days: int = 365,
        constraint: RetentionConstraint | None = None,
        ratings: str = "profile",
        seed: int = 42,
        replicates: int = 1,
        preset_ids: Collection[PresetId] | None = None,
        method: str = "auto",
    ) -> RetentionRecommendation:
        return self.compare_retentions(
            user_id,
            retentions=retentions,
            horizon_days=horizon_days,
            constraint=constraint,
            ratings=ratings,
            seed=seed,
            replicates=replicates,
            preset_ids=preset_ids,
            method=method,
        ).recommended

    def generate_history(
        self,
        request: SyntheticHistoryRequest | None = None,
    ) -> SyntheticHistory:
        """Generate a deterministic synthetic deck and its review history.

        The history is event-level (one log per review) and uses the same
        schedule engine as the forecast, so learning steps, daily limits and
        study-day boundaries are respected. It is not persisted.
        """
        request = request or SyntheticHistoryRequest()
        start = _DEFAULT_HISTORY_START
        calendar = StudyCalendar.from_timezone(
            request.timezone, request.day_start_hour
        )
        start_day = calendar.study_day(start)
        user_id = UserId(UUID(int=0))
        preset_id = PresetId(UUID(int=1000))

        scheduler = SchedulerConfig(
            parameters=request.parameters,
            desired_retention=request.desired_retention,
        )
        scenario = request.scenario
        if scenario is not None:
            if scenario.desired_retention is not None:
                scheduler = scheduler.with_retention(scenario.desired_retention)
            if scenario.maximum_interval_days is not None:
                scheduler = replace(
                    scheduler,
                    maximum_interval=scenario.maximum_interval_days,
                )
            if scenario.learning_steps is not None:
                scheduler = replace(
                    scheduler, learning_steps=scenario.learning_steps
                )
            if scenario.relearning_steps is not None:
                scheduler = replace(
                    scheduler, relearning_steps=scenario.relearning_steps
                )
        limits = DailyLimits(
            new_per_day=(
                scenario.new_per_day
                if scenario is not None and scenario.new_per_day is not None
                else 20
            ),
            reviews_per_day=(
                scenario.reviews_per_day
                if scenario is not None
                and scenario.reviews_per_day is not None
                else 200
            ),
        )
        preset = SchedulingPreset(
            id=preset_id,
            user_id=user_id,
            name="Synthetic",
            scheduler=scheduler,
            limits=limits,
            created_at=start,
            updated_at=start,
        )

        rng = random.Random(request.seed)
        cards: list[Card] = []
        for index in range(request.card_count):
            created_at = start - timedelta(days=rng.randint(0, 30))
            mixed = request.starting_state == "mixed" and index % 2 == 1
            if mixed:
                stability = 10 ** rng.uniform(0.0, 2.0)
                difficulty = rng.uniform(1.0, 10.0)
                last_review = start - timedelta(days=rng.randint(1, 30))
                due = start + timedelta(days=rng.randint(-3, 3))
                cards.append(
                    Card(
                        id=CardId(UUID(int=index + 1)),
                        user_id=user_id,
                        preset_id=preset_id,
                        state=State.REVIEW,
                        step=None,
                        stability=stability,
                        difficulty=difficulty,
                        due=due,
                        last_review=last_review,
                        created_at=created_at,
                        updated_at=last_review,
                        reps=rng.randint(1, 10),
                        lapses=0,
                    )
                )
            else:
                cards.append(
                    Card(
                        id=CardId(UUID(int=index + 1)),
                        user_id=user_id,
                        preset_id=preset_id,
                        state=State.NEW,
                        step=0,
                        stability=None,
                        difficulty=None,
                        due=created_at,
                        last_review=None,
                        created_at=created_at,
                        updated_at=created_at,
                        reps=0,
                        lapses=0,
                    )
                )

        reviewed = [card for card in cards if card.state is not State.NEW]
        new_cards = [card for card in cards if card.state is State.NEW]
        forecast_request = ForecastRequest(
            horizon_days=request.horizon_days,
            scenario=scenario,
            ratings=request.ratings,
            seed=request.seed,
            replicates=1,
            profile=SimulationProfile(),
        )
        logs: list[ReviewLog] = []
        run = self._run_schedule(
            presets={preset.id: preset},
            reviewed=reviewed,
            new_cards=new_cards,
            calendar=calendar,
            start_day=start_day,
            request=forecast_request,
            seed=request.seed,
            logs=logs,
            log_settings=UserSettings(
                user_id=user_id,
                timezone=request.timezone,
                day_start_hour=request.day_start_hour,
            ),
        )
        return SyntheticHistory(
            cards=run.cards,
            logs=tuple(logs),
            seed=request.seed,
            scenario=scenario,
            parameters=request.parameters,
            scheduler=scheduler,
            review_count=len(logs),
            card_count=len(run.cards),
            long_term_review_count=sum(
                1 for log in logs if log.elapsed_study_days > 0
            ),
        )

    # ------------------------------------------------------------------ #
    # Schedule simulation
    # ------------------------------------------------------------------ #

    def _new_cap(
        self,
        presets: dict[PresetId, SchedulingPreset],
        request: ForecastRequest,
    ) -> int:
        if not request.include_new_cards:
            return 0
        per_day = 0
        for preset in presets.values():
            if (
                request.scenario is not None
                and request.scenario.new_per_day is not None
            ):
                per_day += request.scenario.new_per_day
            else:
                per_day += preset.limits.new_per_day
        return per_day * request.horizon_days + 1

    def _run_schedule(
        self,
        *,
        presets: dict[PresetId, SchedulingPreset],
        reviewed: Sequence[Card],
        new_cards: Sequence[Card],
        calendar: StudyCalendar,
        start_day: StudyDay,
        request: ForecastRequest,
        seed: int | None,
        logs: list[ReviewLog] | None = None,
        log_settings: UserSettings | None = None,
    ) -> _RunResult:
        profile = request.profile
        rng = None if request.ratings == "good" else random.Random(seed)
        final_cards: dict[CardId, Card] = {card.id: card for card in reviewed}
        final_cards.update({card.id: card for card in new_cards})

        events: dict[StudyDay, list[_WorkingCard]] = {}
        for card in reviewed:
            preset = presets.get(card.preset_id)
            if preset is None:
                raise PresetNotFound(card.preset_id)
            day = calendar.study_day(card.due)
            if day < start_day:
                day = start_day
            if day > start_day.add_days(request.horizon_days - 1):
                continue
            events.setdefault(day, []).append(_WorkingCard(card=card, preset=preset))

        pending_new = sorted(
            (
                _WorkingCard(card=card, preset=presets[card.preset_id])
                for card in new_cards
                if card.preset_id in presets
                and self._new_limit(presets[card.preset_id], request.scenario) > 0
            ),
            key=lambda item: (item.card.created_at, item.card.id),
        )

        days: list[_DayCounts] = []
        backlog: list[_WorkingCard] = []
        measured_correct = 0
        measured_total = 0

        # A default profile is validated once per run, not once per review event.
        cost_profile = profile or SimulationProfile()
        scheduler_cache: dict[
            tuple[PresetId, float | None, int | None], SchedulerConfig
        ] = {}

        for offset in range(request.horizon_days):
            day = start_day.add_days(offset)
            day_start, day_end = calendar.day_bounds(day)
            heap: list[tuple[datetime, CardId, _WorkingCard]] = []
            counts = _DayCounts()

            initial = backlog + events.pop(day, [])
            backlog = []
            for item in initial:
                heapq.heappush(
                    heap, (max(item.card.due, day_start), item.card.id, item)
                )
            counts.overdue_reviews = sum(
                1
                for item in initial
                if item.card.state is State.REVIEW and item.card.due < day_start
            )

            review_used: Counter[PresetId] = Counter()
            new_used: Counter[PresetId] = Counter()
            review_instant = self._review_instant(day, calendar, request.review_hour_local)

            # Queue today's new cards. The limit is per preset and per day.
            remaining_new: list[_WorkingCard] = []
            for item in pending_new:
                new_limit = self._new_limit(item.preset, request.scenario)
                if new_used[item.preset.id] >= new_limit:
                    remaining_new.append(item)
                    continue
                at = max(review_instant, item.card.created_at)
                if at >= day_end:
                    at = day_end - timedelta(microseconds=1)
                queued = replace(item, card=replace(item.card, due=at))
                heapq.heappush(heap, (at, queued.card.id, queued))
                new_used[item.preset.id] += 1
            pending_new = remaining_new

            processed = 0
            while heap:
                due, _card_id, item = heapq.heappop(heap)
                if due >= day_end:
                    heapq.heappush(heap, (due, _card_id, item))
                    break
                state_before = item.card.state
                if state_before is State.REVIEW:
                    review_limit = self._review_limit(item.preset, request.scenario)
                    if review_used[item.preset.id] >= review_limit:
                        backlog.append(item)
                        continue
                    review_used[item.preset.id] += 1

                at = max(due, day_start)
                scheduler_key = (
                    item.preset.id,
                    item.card.retention_override,
                    id(request.scenario),
                )
                scheduler = scheduler_cache.get(scheduler_key)
                if scheduler is None:
                    scheduler = self._scheduler_for(
                        item.preset, item.card, request.scenario
                    )
                    scheduler_cache[scheduler_key] = scheduler
                step = self._review(
                    item,
                    at,
                    calendar,
                    profile,
                    rng,
                    scheduler,
                    cost_profile,
                )
                next_item = step.item
                state = step.state_before
                rating = step.rating
                final_cards[next_item.card.id] = next_item.card
                if logs is not None and log_settings is not None:
                    logs.append(
                        self._review_log(
                            step,
                            log_settings,
                            calendar,
                            len(logs) + 1,
                        )
                    )
                if state is State.NEW:
                    counts.new_introduced += 1
                elif state is State.REVIEW:
                    counts.review_reviews += 1
                    if rating is not Rating.AGAIN:
                        counts.correct_reviews += 1
                else:
                    counts.learning_reviews += 1

                counts.seconds += cost_profile.state_rating_costs[
                    _cost_row(state)
                ][int(rating) - 1]

                processed += 1
                if processed >= _MAX_EVENTS_PER_DAY:
                    counts.overloaded = True
                    self._park(next_item, backlog, pending_new)
                    for _, _, leftover in heap:
                        self._park(leftover, backlog, pending_new)
                    heap.clear()
                    break

                if next_item.card.due < day_end:
                    heapq.heappush(
                        heap,
                        (
                            max(next_item.card.due, day_start),
                            next_item.card.id,
                            next_item,
                        ),
                    )
                else:
                    next_day = calendar.study_day(next_item.card.due)
                    if next_day <= start_day.add_days(request.horizon_days - 1):
                        events.setdefault(next_day, []).append(next_item)

            # Anything left in the heap is due on this day but was not processed
            # (only possible when a guard fired); keep it for the next day.
            for _, _, item in heap:
                self._park(item, backlog, pending_new)

            measured_correct += counts.correct_reviews
            measured_total += counts.review_reviews
            counts.overloaded = counts.overloaded or bool(backlog) or (
                counts.overdue_reviews > 0
            )
            if request.max_reviews_per_day is not None:
                counts.overloaded = counts.overloaded or (
                    counts.total_reviews > request.max_reviews_per_day
                )
            if request.max_seconds_per_day is not None:
                counts.overloaded = counts.overloaded or (
                    counts.seconds > request.max_seconds_per_day
                )
            days.append(counts)

        return _RunResult(
            days=tuple(days),
            backlog_at_end=len(backlog),
            pending_new_at_end=len(pending_new),
            measured_retention=(
                measured_correct / measured_total
                if request.ratings == "profile" and measured_total
                else None
            ),
            cards=tuple(final_cards.values()),
        )

    def _review(
        self,
        item: _WorkingCard,
        at: datetime,
        calendar: StudyCalendar,
        profile: SimulationProfile | None,
        rng: random.Random | None,
        scheduler: SchedulerConfig,
        cost_profile: SimulationProfile,
    ) -> _ReviewStep:
        study_days, engine_days = elapsed_days(item.card, at, calendar)
        rating = self._choose_rating(
            item, at, engine_days, scheduler, profile, rng
        )
        outcome = self._engine.review(
            item.card,
            rating,
            at,
            study_days,
            engine_days,
            scheduler,
            fuzzing=False,
        )
        due = apply_due_policy(outcome, calendar, at)
        card = replace(
            item.card,
            state=outcome.state_after,
            step=outcome.step_after,
            stability=outcome.stability_after,
            difficulty=outcome.difficulty_after,
            due=due,
            last_review=at,
            updated_at=at,
            reps=item.card.reps + 1,
            lapses=item.card.lapses
            + (
                1
                if rating is Rating.AGAIN and item.card.state is State.REVIEW
                else 0
            ),
        )
        cost_seconds = cost_profile.state_rating_costs[
            _cost_row(item.card.state)
        ][int(rating) - 1]
        return _ReviewStep(
            item=_WorkingCard(
                card=card, preset=item.preset, last_rating=rating
            ),
            card_before=item.card,
            rating=rating,
            state_before=item.card.state,
            outcome=outcome,
            at=at,
            study_days=study_days,
            engine_days=engine_days,
            scheduler=scheduler,
            duration_ms=int(round(cost_seconds * 1000)),
        )

    @staticmethod
    def _review_log(
        step: _ReviewStep,
        settings: UserSettings,
        calendar: StudyCalendar,
        sequence: int,
    ) -> ReviewLog:
        offset = step.at.astimezone(calendar.tz).utcoffset()
        offset_minutes = 0 if offset is None else int(offset.total_seconds() // 60)
        due = step.item.card.due
        return ReviewLog(
            id=ReviewLogId(UUID(int=sequence)),
            user_id=step.item.card.user_id,
            card_id=step.item.card.id,
            preset_id=step.item.preset.id,
            preset_version=step.item.preset.version,
            sequence=step.card_before.reps,
            parameters_hash=step.scheduler.parameters_hash,
            rating=step.rating,
            review_time=step.at,
            study_day=calendar.study_day(step.at),
            timezone=settings.timezone,
            day_start_hour=settings.day_start_hour,
            utc_offset_minutes=offset_minutes,
            elapsed_study_days=step.study_days,
            elapsed_engine_days=step.engine_days,
            effective_desired_retention=step.scheduler.desired_retention,
            retention_source=RetentionSource.PRESET,
            state_before=step.state_before,
            step_before=step.card_before.step,
            stability_before=step.outcome.stability_before,
            difficulty_before=step.outcome.difficulty_before,
            state_after=step.outcome.state_after,
            step_after=step.outcome.step_after,
            stability_after=step.outcome.stability_after,
            difficulty_after=step.outcome.difficulty_after,
            scheduled_interval_days=(
                step.outcome.interval_days
                if step.outcome.state_after is State.REVIEW
                else 0
            ),
            scheduled_interval_seconds=int((due - step.at).total_seconds()),
            duration_ms=step.duration_ms,
            created_at=step.at,
        )

    def _choose_rating(
        self,
        item: _WorkingCard,
        at: datetime,
        engine_days: int,
        scheduler: SchedulerConfig,
        profile: SimulationProfile | None,
        rng: random.Random | None,
    ) -> Rating:
        if rng is None or profile is None:
            return Rating.GOOD
        state = item.card.state
        if state is State.NEW:
            return _weighted(
                rng,
                (Rating.AGAIN, Rating.HARD, Rating.GOOD, Rating.EASY),
                profile.first_rating_prob,
            )
        if state is State.REVIEW:
            retrievability = self._engine.retrievability(
                item.card, at, engine_days, scheduler
            )
            if rng.random() >= retrievability:
                return Rating.AGAIN
            return _weighted(
                rng,
                (Rating.HARD, Rating.GOOD, Rating.EASY),
                profile.review_rating_prob,
            )
        row = 0 if item.last_rating is None else min(int(item.last_rating) - 1, 2)
        transitions = (
            profile.relearning_step_transitions
            if state is State.RELEARNING
            else profile.learning_step_transitions
        )
        return _weighted(
            rng,
            (Rating.AGAIN, Rating.HARD, Rating.GOOD, Rating.EASY),
            transitions[row],
        )

    def _scheduler_for(
        self,
        preset: SchedulingPreset,
        card: Card,
        scenario: WhatIfScenario | None,
    ) -> SchedulerConfig:
        if scenario is not None and scenario.desired_retention is not None:
            scheduler = preset.scheduler.with_retention(scenario.desired_retention)
        else:
            scheduler = self._resolver.resolve(preset, card, None).scheduler
        if scenario is not None:
            if scenario.maximum_interval_days is not None:
                scheduler = replace(
                    scheduler, maximum_interval=scenario.maximum_interval_days
                )
            if scenario.learning_steps is not None:
                scheduler = replace(
                    scheduler, learning_steps=scenario.learning_steps
                )
            if scenario.relearning_steps is not None:
                scheduler = replace(
                    scheduler, relearning_steps=scenario.relearning_steps
                )
        return scheduler

    @staticmethod
    def _park(
        item: _WorkingCard,
        backlog: list[_WorkingCard],
        pending_new: list[_WorkingCard],
    ) -> None:
        if item.card.state is State.NEW:
            pending_new.append(item)
        else:
            backlog.append(item)

    @staticmethod
    def _new_limit(
        preset: SchedulingPreset, scenario: WhatIfScenario | None
    ) -> int:
        if scenario is not None and scenario.new_per_day is not None:
            return scenario.new_per_day
        return preset.limits.new_per_day

    @staticmethod
    def _review_limit(
        preset: SchedulingPreset, scenario: WhatIfScenario | None
    ) -> int:
        if scenario is not None and scenario.reviews_per_day is not None:
            return scenario.reviews_per_day
        return preset.limits.reviews_per_day

    @staticmethod
    def _review_instant(
        day: StudyDay,
        calendar: StudyCalendar,
        review_hour_local: int | None,
    ) -> datetime:
        if review_hour_local is None:
            return calendar.day_start(day)
        local_date = day.value
        if review_hour_local < calendar.day_start_hour:
            local_date = day.add_days(1).value
        local = datetime.combine(
            local_date, time(hour=review_hour_local), tzinfo=calendar.tz
        )
        instant = local.astimezone(UTC)
        start, end = calendar.day_bounds(day)
        return min(max(instant, start), end - timedelta(microseconds=1))

    # ------------------------------------------------------------------ #
    # Aggregation and recommendations
    # ------------------------------------------------------------------ #

    def _average_days(
        self,
        runs: Sequence[_RunResult],
        start_day: StudyDay,
        horizon_days: int,
    ) -> tuple[ProjectedDay, ...]:
        days: list[ProjectedDay] = []
        for offset in range(horizon_days):
            samples = [run.days[offset] for run in runs]
            days.append(
                ProjectedDay(
                    study_day=start_day.add_days(offset),
                    new_introduced=round(
                        sum(item.new_introduced for item in samples) / len(samples)
                    ),
                    learning_reviews=round(
                        sum(item.learning_reviews for item in samples) / len(samples)
                    ),
                    review_reviews=round(
                        sum(item.review_reviews for item in samples) / len(samples)
                    ),
                    total_reviews=round(
                        sum(item.total_reviews for item in samples) / len(samples)
                    ),
                    estimated_seconds=sum(
                        item.seconds for item in samples
                    )
                    / len(samples),
                    overdue_reviews=round(
                        sum(item.overdue_reviews for item in samples) / len(samples)
                    ),
                    overloaded=any(item.overloaded for item in samples),
                )
            )
        return tuple(days)

    @staticmethod
    def _static_forecast(
        reviewed: Sequence[Card],
        calendar: StudyCalendar,
        start_day: StudyDay,
        last_day: StudyDay,
    ) -> tuple[tuple[StudyDay, int], ...]:
        counts: Counter[StudyDay] = Counter()
        for card in reviewed:
            day = calendar.study_day(card.due)
            if start_day <= day <= last_day:
                counts[day] += 1
        return tuple(
            (
                start_day.add_days(offset),
                counts[start_day.add_days(offset)],
            )
            for offset in range(start_day.days_until(last_day) + 1)
        )

    @staticmethod
    def _within_constraint(
        forecast: WorkloadForecast, constraint: RetentionConstraint | None
    ) -> bool:
        if constraint is None:
            return True
        if (
            constraint.max_reviews_per_day is not None
            and forecast.peak_reviews_per_day > constraint.max_reviews_per_day
        ):
            return False
        if constraint.max_seconds_per_day is not None:
            peak_seconds = max(
                (day.estimated_seconds for day in forecast.days), default=0.0
            )
            if peak_seconds > constraint.max_seconds_per_day:
                return False
        return True

    def _official_optimum(
        self,
        user_id: UserId,
        horizon_days: int,
        seed: int,
        method: str,
        preset_ids: Collection[PresetId] | None,
    ) -> float | None:
        if self._simulation_engine is None or method == "grid":
            return None
        probe = ForecastRequest(
            horizon_days=horizon_days,
            ratings="profile",
            seed=seed,
            replicates=1,
        )
        try:
            simulation = self._upstream_request(user_id, probe, preset_ids)[0]
        except (
            ValidationError,
            SimulationError,
            SettingsNotFound,
            PresetNotFound,
        ):
            return None
        if (
            method == "auto"
            and simulation.limits.deck_size * simulation.limits.learn_span_days
            > 200_000
        ):
            return None
        try:
            return self._simulation_engine.optimal_retention(simulation)
        except (SimulationError, ValidationError):
            return None

    @staticmethod
    def _recommend(
        points: Sequence[RetentionWorkloadPoint],
        constraint: RetentionConstraint | None,
    ) -> RetentionRecommendation:
        feasible = [point for point in points if point.feasible]
        if feasible:
            chosen = max(feasible, key=lambda point: point.retention)
            return RetentionRecommendation(
                retention=chosen.retention,
                method="grid",
                feasible=True,
                constraint=constraint,
            )
        chosen = min(
            points,
            key=lambda point: (point.mean_reviews_per_day, -point.retention),
        )
        return RetentionRecommendation(
            retention=chosen.retention,
            method="grid",
            feasible=False,
            constraint=constraint,
            notes=("no retention in the grid meets the constraint",),
        )

    def _outcome(
        self, scenario: WhatIfScenario, forecast: WorkloadForecast
    ) -> ScenarioOutcome:
        return ScenarioOutcome(
            label=scenario.label,
            scenario=scenario,
            schedule_length_days=forecast.schedule_length_days,
            total_reviews=forecast.total_reviews,
            mean_reviews_per_day=forecast.mean_reviews_per_day,
            peak_reviews_per_day=forecast.peak_reviews_per_day,
            total_seconds=forecast.total_seconds,
            measured_retention=forecast.measured_retention,
            truncated=forecast.truncated,
            overloaded_days=len(forecast.overloaded_days),
        )
