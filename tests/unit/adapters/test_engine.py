from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import fsrs
import pytest

from fsrs_core.adapters.fsrs import PyFsrsEngine
from fsrs_core.domain import Card, SchedulerConfig, SchedulingPreset
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import InvalidSchedulerConfig
from fsrs_core.kernel.ids import CardId, UserId

NOW = datetime(2026, 10, 30, 9, 0, tzinfo=UTC)


def make_review_card(
    *,
    stability: float = 10.0,
    difficulty: float = 5.0,
    last_review_days: int = 3,
    due: datetime | None = None,
) -> Card:
    user = UserId(uuid4())
    return Card(
        id=CardId(uuid4()),
        user_id=user,
        preset_id=SchedulingPreset.default(user, now=NOW).id,
        state=State.REVIEW,
        step=None,
        stability=stability,
        difficulty=difficulty,
        due=due or NOW,
        last_review=NOW - timedelta(days=last_review_days),
        created_at=NOW - timedelta(days=30),
        updated_at=NOW,
        reps=5,
    )


def test_defaults_match_py_fsrs() -> None:
    assert SchedulerConfig().parameters == fsrs.scheduler.DEFAULT_PARAMETERS


def test_new_card_review() -> None:
    user = UserId(uuid4())
    preset = SchedulingPreset.default(user, now=NOW)
    card = Card.new(user, preset.id, NOW)
    engine = PyFsrsEngine()
    outcome = engine.review(card, Rating.GOOD, NOW, 0, 0, preset.scheduler, fuzzing=False)
    assert outcome.state_after is State.LEARNING
    assert outcome.step_after == 1
    assert outcome.stability_after == pytest.approx(2.3065)
    assert outcome.due_raw == NOW + timedelta(minutes=10)
    assert outcome.interval_days == 0


def test_golden_cross_day_against_direct_py_fsrs() -> None:
    card = make_review_card(last_review_days=3)
    engine = PyFsrsEngine()
    outcome = engine.review(card, Rating.GOOD, NOW, 3, 3, SchedulerConfig(), fuzzing=False)

    direct = fsrs.Card(
        card_id=card.id.int,
        state=fsrs.State.Review,
        step=None,
        stability=card.stability,
        difficulty=card.difficulty,
        due=NOW,
        last_review=NOW - timedelta(days=3),
    )
    scheduled = fsrs.Scheduler(enable_fuzzing=False)
    updated, _ = scheduled.review_card(direct, fsrs.Rating.Good, review_datetime=NOW)

    assert outcome.state_after is State.REVIEW
    assert outcome.stability_after == pytest.approx(updated.stability)
    assert outcome.difficulty_after == pytest.approx(updated.difficulty)
    assert outcome.due_raw == updated.due


def test_golden_same_day_against_direct_py_fsrs() -> None:
    card = make_review_card(last_review_days=0)
    engine = PyFsrsEngine()
    outcome = engine.review(card, Rating.AGAIN, NOW, 0, 0, SchedulerConfig(), fuzzing=False)

    direct = fsrs.Card(
        card_id=card.id.int,
        state=fsrs.State.Review,
        step=None,
        stability=card.stability,
        difficulty=card.difficulty,
        due=NOW,
        last_review=NOW - timedelta(hours=1),
    )
    updated, _ = fsrs.Scheduler(enable_fuzzing=False).review_card(
        direct,
        fsrs.Rating.Again,
        review_datetime=NOW,
    )
    assert outcome.stability_after == pytest.approx(updated.stability)
    assert outcome.difficulty_after == pytest.approx(updated.difficulty)


def test_preview_is_unfuzzed_and_deterministic() -> None:
    card = make_review_card(stability=50.0, last_review_days=7)
    engine = PyFsrsEngine()
    first = engine.preview(card, NOW, 7, 7, SchedulerConfig())
    second = engine.preview(card, NOW, 7, 7, SchedulerConfig())
    assert set(first) == set(Rating)
    for rating in Rating:
        assert first[rating].due_raw == second[rating].due_raw
        assert first[rating].stability_after == second[rating].stability_after


def test_preview_matches_individual_reviews() -> None:
    card = make_review_card(stability=50.0, last_review_days=7)
    engine = PyFsrsEngine()
    config = SchedulerConfig()
    preview = engine.preview(card, NOW, 7, 7, config)
    for rating in Rating:
        direct = engine.review(
            card,
            rating,
            NOW,
            7,
            7,
            config,
            fuzzing=False,
        )
        assert preview[rating] == direct


def test_engine_reuses_the_native_handle_for_the_same_config() -> None:
    engine = PyFsrsEngine()
    config = SchedulerConfig()
    same_config = config.with_retention(config.desired_retention)
    assert same_config is config
    assert engine._handle(config) is engine._handle(same_config)


def test_engine_reuses_the_native_handle_for_an_equal_config() -> None:
    engine = PyFsrsEngine()
    config = SchedulerConfig()
    clone = replace(config, desired_retention=config.desired_retention)
    assert clone is not config
    assert clone == config
    assert engine._handle(config) is engine._handle(clone)


def test_retrievability_at_stability_is_90_percent() -> None:
    card = make_review_card(stability=10.0, last_review_days=10)
    engine = PyFsrsEngine()
    value = engine.retrievability(card, NOW, 10, SchedulerConfig())
    assert value == pytest.approx(0.9, abs=1e-6)


def test_retrievability_of_new_card_is_zero() -> None:
    user = UserId(uuid4())
    preset = SchedulingPreset.default(user, now=NOW)
    card = Card.new(user, preset.id, NOW)
    assert PyFsrsEngine().retrievability(card, NOW, 0, preset.scheduler) == 0.0


def test_maximum_interval_is_respected() -> None:
    card = make_review_card(stability=10_000.0, last_review_days=10)
    config = SchedulerConfig(maximum_interval=5)
    outcome = PyFsrsEngine().review(card, Rating.EASY, NOW, 10, 10, config, fuzzing=False)
    assert outcome.interval_days <= 5


def test_validate_config_rejects_out_of_bounds_parameters() -> None:
    config = SchedulerConfig(parameters=(-1.0, *SchedulerConfig().parameters[1:]))
    with pytest.raises(InvalidSchedulerConfig):
        PyFsrsEngine().validate_config(config)
