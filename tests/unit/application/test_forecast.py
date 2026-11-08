from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from fsrs_core.application.forecast_service import ForecastService
from fsrs_core.domain import Card, DailyLimits, SchedulingPreset
from fsrs_core.domain.simulation import (
    ForecastRequest,
    RetentionConstraint,
    SimulationDay,
    SimulationProfile,
    SimulationSeries,
    SyntheticHistoryRequest,
    WhatIfScenario,
)
from fsrs_core.kernel.clock import FixedClock
from fsrs_core.kernel.errors import ValidationError
from fsrs_core.kernel.ids import UserId
from fsrs_core.ports.unit_of_work import UnitOfWorkFactory
from tests.helpers import add_card, make_review_card


@pytest.fixture
def service(
    uow_factory: UnitOfWorkFactory,
    engine,
    now,
) -> ForecastService:
    return ForecastService(uow_factory, engine, FixedClock(now))


def _add_new(uow_factory: UnitOfWorkFactory, user: UserId, preset, now, count: int) -> None:
    for _ in range(count):
        add_card(uow_factory, user, Card.new(user, preset.id, now))


def _set_limits(
    uow_factory: UnitOfWorkFactory,
    user: UserId,
    preset: SchedulingPreset,
    now,
    *,
    new_per_day: int | None = None,
    reviews_per_day: int | None = None,
) -> SchedulingPreset:
    limits = DailyLimits(
        new_per_day=preset.limits.new_per_day if new_per_day is None else new_per_day,
        reviews_per_day=(
            preset.limits.reviews_per_day
            if reviews_per_day is None
            else reviews_per_day
        ),
    )
    updated = preset.with_limits(limits, now=now)
    with uow_factory() as uow:
        uow.presets.save(user, updated, expected_version=preset.version)
        uow.commit()
    return updated


def test_new_card_is_introduced_and_graduates(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    _add_new(uow_factory, user, preset, now, 1)

    forecast = service.forecast(user, ForecastRequest(horizon_days=3))

    assert forecast.days[0].new_introduced == 1
    assert forecast.days[0].learning_reviews == 1
    assert forecast.days[2].review_reviews == 1
    assert forecast.total_reviews == 3
    assert forecast.truncated is False
    assert forecast.measured_retention is None


def test_review_limit_builds_a_backlog_and_truncates(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    preset = _set_limits(uow_factory, user, preset, now, reviews_per_day=1)
    for _ in range(3):
        add_card(uow_factory, user, make_review_card(user, preset, now))

    forecast = service.forecast(
        user, ForecastRequest(horizon_days=1, include_new_cards=False)
    )

    assert forecast.days[0].review_reviews == 1
    assert forecast.backlog_at_end == 2
    assert forecast.truncated is True
    assert forecast.schedule_length_days is None
    assert forecast.overloaded_days


def test_overdue_reviews_are_flagged(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    add_card(
        uow_factory,
        user,
        make_review_card(user, preset, now, due=now - timedelta(days=1)),
    )

    forecast = service.forecast(
        user, ForecastRequest(horizon_days=2, include_new_cards=False)
    )

    assert forecast.days[0].overdue_reviews == 1
    assert forecast.days[0].overloaded is True


def test_new_limit_zero_introduces_nothing(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    preset = _set_limits(uow_factory, user, preset, now, new_per_day=0)
    _add_new(uow_factory, user, preset, now, 2)

    forecast = service.forecast(user, ForecastRequest(horizon_days=3))

    assert sum(day.new_introduced for day in forecast.days) == 0
    assert forecast.pending_new_at_end == 0
    assert forecast.truncated is False


def test_static_forecast_uses_existing_due_dates(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    add_card(uow_factory, user, make_review_card(user, preset, now))
    add_card(
        uow_factory,
        user,
        make_review_card(user, preset, now, due=now + timedelta(days=1)),
    )

    forecast = service.forecast(
        user, ForecastRequest(horizon_days=3, include_new_cards=False)
    )

    counts = dict(forecast.static_forecast)
    assert counts[forecast.days[0].study_day] == 1
    assert counts[forecast.days[1].study_day] == 1


def test_profile_mode_is_reproducible_with_a_seed(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    for _ in range(5):
        add_card(uow_factory, user, make_review_card(user, preset, now))

    first = service.forecast(
        user, ForecastRequest(horizon_days=10, ratings="profile", seed=7)
    )
    second = service.forecast(
        user, ForecastRequest(horizon_days=10, ratings="profile", seed=7)
    )

    assert first == second
    assert first.measured_retention is not None


def test_learning_step_crosses_into_the_next_study_day(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    updated = preset.with_scheduler(
        replace(
            preset.scheduler,
            learning_steps=(timedelta(minutes=1), timedelta(hours=23)),
        ),
        now=now,
    )
    with uow_factory() as uow:
        uow.presets.save(user, updated, expected_version=preset.version)
        uow.commit()
    _add_new(uow_factory, user, updated, now, 1)

    forecast = service.forecast(
        user, ForecastRequest(horizon_days=3, include_new_cards=True)
    )

    assert forecast.days[0].new_introduced == 1
    assert forecast.days[0].learning_reviews == 0
    assert forecast.days[1].learning_reviews == 1


def test_compare_scenarios_reports_baseline_and_overrides(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    _add_new(uow_factory, user, preset, now, 4)

    comparison = service.compare_scenarios(
        user,
        [
            WhatIfScenario(label="baseline"),
            WhatIfScenario(label="fewer-new", new_per_day=1),
        ],
        horizon_days=5,
        ratings="good",
    )

    assert comparison.baseline is not None
    assert [item.label for item in comparison.outcomes] == ["baseline", "fewer-new"]
    assert comparison.outcomes[1].peak_reviews_per_day < (
        comparison.outcomes[0].peak_reviews_per_day
    )


def test_compare_retentions_recommends_the_highest_feasible(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    for _ in range(3):
        add_card(uow_factory, user, make_review_card(user, preset, now))

    comparison = service.compare_retentions(
        user,
        retentions=(0.8, 0.9),
        horizon_days=10,
        ratings="good",
    )

    assert [point.retention for point in comparison.points] == [0.8, 0.9]
    assert comparison.recommended.retention == 0.9
    assert comparison.recommended.feasible is True


def test_retention_constraint_marks_over_budget_points_infeasible(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    for _ in range(8):
        add_card(uow_factory, user, make_review_card(user, preset, now))

    comparison = service.compare_retentions(
        user,
        retentions=(0.8,),
        horizon_days=2,
        constraint=RetentionConstraint(max_reviews_per_day=1),
        ratings="good",
    )

    assert comparison.points[0].feasible is False
    assert comparison.recommended.feasible is False
    assert comparison.recommended.retention == 0.8


class _FakeSimulationEngine:
    def __init__(self, series: SimulationSeries) -> None:
        self.series = series
        self.requests: list[object] = []

    def simulate(self, request):
        self.requests.append(request)
        return self.series

    def expected_workload_seconds(self, request) -> float:
        return 100.0

    def optimal_retention(self, request) -> float:
        return 0.86

    def extract_profile(self, logs, *, day_cutoff, smooth: bool = True) -> SimulationProfile:
        return SimulationProfile()


def _upstream_service(uow_factory, engine, now):
    series = SimulationSeries(
        days=(
            SimulationDay(
                day=0,
                memorized=2.0,
                reviews=2,
                learn=1,
                new_introduced=1,
                introduced_total=3,
                seconds=25.0,
                correct=2,
            ),
            SimulationDay(
                day=1,
                memorized=2.0,
                reviews=0,
                learn=0,
                new_introduced=0,
                introduced_total=3,
                seconds=0.0,
                correct=0,
            ),
        ),
        average_desired_retention=0.9,
    )
    fake = _FakeSimulationEngine(series)
    service = ForecastService(
        uow_factory, engine, FixedClock(now), simulation_engine=fake
    )
    return service, fake


def test_upstream_forecast_maps_series_and_labels_assumptions(
    seeded, user, uow_factory, engine, now
) -> None:
    preset, _settings = seeded
    _add_new(uow_factory, user, preset, now, 1)
    add_card(uow_factory, user, make_review_card(user, preset, now))
    service, fake = _upstream_service(uow_factory, engine, now)

    forecast = service.forecast_upstream(
        user, ForecastRequest(horizon_days=2, ratings="profile", seed=7)
    )

    assert forecast.assumptions.method == "upstream"
    assert forecast.assumptions.timezone_aware is False
    assert forecast.total_reviews == 3
    assert forecast.measured_retention == 1.0
    assert forecast.pending_new_at_end == 0
    assert forecast.truncated is False
    assert fake.requests


def test_hybrid_forecast_returns_both_blocks(
    seeded, user, uow_factory, engine, now
) -> None:
    preset, _settings = seeded
    add_card(uow_factory, user, make_review_card(user, preset, now))
    service, _fake = _upstream_service(uow_factory, engine, now)

    hybrid = service.forecast_hybrid(
        user, ForecastRequest(horizon_days=2, ratings="profile", seed=7)
    )

    assert hybrid.schedule.assumptions.method == "schedule"
    assert hybrid.upstream.assumptions.method == "upstream"
    assert set(hybrid.divergence) == {
        "mean_reviews_per_day",
        "peak_reviews_per_day",
        "total_reviews",
        "total_seconds",
    }


def test_official_optimum_is_included_when_requested(
    seeded, user, uow_factory, engine, now
) -> None:
    preset, _settings = seeded
    add_card(uow_factory, user, make_review_card(user, preset, now))
    service, _fake = _upstream_service(uow_factory, engine, now)

    comparison = service.compare_retentions(
        user,
        retentions=(0.8, 0.9),
        horizon_days=2,
        ratings="profile",
        method="optimal",
    )

    assert comparison.official_optimum == 0.86
    assert comparison.recommended.official_optimum == 0.86

    grid = service.compare_retentions(
        user,
        retentions=(0.8, 0.9),
        horizon_days=2,
        ratings="profile",
        method="grid",
    )
    assert grid.official_optimum is None


def test_upstream_forecast_requires_an_engine(
    service, seeded, user, uow_factory, now
) -> None:
    preset, _settings = seeded
    add_card(uow_factory, user, make_review_card(user, preset, now))

    with pytest.raises(ValidationError, match="no simulation engine"):
        service.forecast_upstream(
            user, ForecastRequest(horizon_days=2, ratings="profile")
        )


def test_generate_history_is_deterministic(service) -> None:
    request = SyntheticHistoryRequest(
        card_count=12,
        horizon_days=30,
        seed=3,
        starting_state="mixed",
    )

    first = service.generate_history(request)
    second = service.generate_history(request)

    assert first == second
    assert first.card_count == 12
    assert first.review_count > 0
    assert first.long_term_review_count > 0
    assert first.scheduler.desired_retention == 0.9
    assert len({log.id for log in first.logs}) == len(first.logs)
    assert len({log.user_id for log in first.logs}) == 1


def test_generated_history_can_be_optimized(service) -> None:
    history = service.generate_history(
        SyntheticHistoryRequest(
            card_count=100,
            horizon_days=180,
            seed=5,
            starting_state="mixed",
            ratings="profile",
        )
    )

    from fsrs_core.adapters.fsrs.optimizer import RustOptimizer
    from fsrs_core.application.optimizer_service import OptimizerService

    status = OptimizerService(RustOptimizer()).status(list(history.logs))

    assert status.can_optimize is True
    assert status.card_count == 100
