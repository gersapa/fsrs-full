from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from helpers import add_card, make_learning_card, make_review_card

from fsrs_core.adapters.memory import MemoryUnitOfWorkFactory
from fsrs_core.application import (
    EffectiveConfigResolver,
    QueueService,
    ReviewReplayer,
    ReviewService,
    StatsService,
)
from fsrs_core.domain import (
    Card,
    DailyLimits,
    SchedulerConfig,
    SchedulingPreset,
    UserSettings,
)
from fsrs_core.kernel.clock import FixedClock
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import (
    CardNotFound,
    ConcurrencyConflict,
    DailyLimitExceeded,
    DuplicateReview,
    InvalidReviewTime,
    InvalidSchedulerConfig,
    PresetInUse,
    ValidationError,
)
from fsrs_core.kernel.ids import ReviewLogId, UserId
from fsrs_core.ports.scheduler_engine import SchedulerEngine

NOW = datetime(2026, 10, 30, 9, 0, tzinfo=UTC)


def service(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    now: datetime = NOW,
) -> ReviewService:
    return ReviewService(uow_factory, engine, FixedClock(now))


def update_preset(
    uow_factory: MemoryUnitOfWorkFactory,
    user: UserId,
    original: SchedulingPreset,
    updated: SchedulingPreset,
) -> SchedulingPreset:
    with uow_factory() as uow:
        saved = uow.presets.save(user, updated, expected_version=original.version)
        uow.commit()
    return saved


def test_new_card_review_creates_card_and_log(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    card = add_card(uow_factory, user, Card.new(user, preset.id, now))
    result = service(uow_factory, engine, now).submit(user, card.id, Rating.GOOD)
    assert result.card.state is State.LEARNING
    assert result.card.step == 1
    assert result.card.reps == 1
    assert result.card.version == 1
    assert result.log.state_before is State.NEW
    assert result.log.step_before == 0
    assert result.log.effective_desired_retention == 0.9
    assert result.log.preset_version == 0


def test_idempotent_submit(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    card = add_card(uow_factory, user, Card.new(user, preset.id, now))
    review_log_id = ReviewLogId(uuid4())
    svc = service(uow_factory, engine, now)
    first = svc.submit(user, card.id, Rating.GOOD, review_log_id=review_log_id)
    second = svc.submit(user, card.id, Rating.GOOD, review_log_id=review_log_id)
    assert second.log.id == first.log.id
    assert second.card.version == first.card.version
    with uow_factory() as uow:
        assert len(uow.review_logs.list_for_card(user, card.id)) == 1


def test_version_conflict_leaves_no_log(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    card = add_card(uow_factory, user, Card.new(user, preset.id, now))
    with pytest.raises(ConcurrencyConflict):
        service(uow_factory, engine, now).submit(
            user,
            card.id,
            Rating.GOOD,
            expected_version=99,
        )
    with uow_factory() as uow:
        assert uow.cards.get(user, card.id).version == 0  # type: ignore[union-attr]
        assert uow.review_logs.list_for_card(user, card.id) == ()


def test_daily_new_limit(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    limited = update_preset(
        uow_factory,
        user,
        preset,
        preset.with_limits(DailyLimits(new_per_day=1), now=now),
    )
    first = add_card(uow_factory, user, Card.new(user, limited.id, now))
    second = add_card(uow_factory, user, Card.new(user, limited.id, now))
    svc = service(uow_factory, engine, now)
    svc.submit(user, first.id, Rating.GOOD)
    with pytest.raises(DailyLimitExceeded):
        svc.submit(user, second.id, Rating.GOOD)


def test_learning_steps_bypass_review_limit(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    limited = update_preset(
        uow_factory,
        user,
        preset,
        preset.with_limits(DailyLimits(reviews_per_day=0), now=now),
    )
    card = add_card(uow_factory, user, make_learning_card(user, limited, now))
    result = service(uow_factory, engine, now).submit(user, card.id, Rating.GOOD)
    assert result.log.state_before is State.LEARNING


def test_review_limit_is_enforced(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    limited = update_preset(
        uow_factory,
        user,
        preset,
        preset.with_limits(DailyLimits(reviews_per_day=1), now=now),
    )
    first = add_card(uow_factory, user, make_review_card(user, limited, now))
    second = add_card(uow_factory, user, make_review_card(user, limited, now))
    svc = service(uow_factory, engine, now)
    svc.submit(user, first.id, Rating.GOOD)
    with pytest.raises(DailyLimitExceeded):
        svc.submit(user, second.id, Rating.GOOD)


def test_retention_override_precedence_is_recorded_in_log(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    card_override = add_card(
        uow_factory,
        user,
        make_review_card(user, preset, now, retention_override=0.95),
    )
    deck_override = add_card(uow_factory, user, make_review_card(user, preset, now))
    preset_only = add_card(uow_factory, user, make_review_card(user, preset, now))
    svc = service(uow_factory, engine, now)

    first = svc.submit(user, card_override.id, Rating.GOOD)
    assert first.log.effective_desired_retention == 0.95
    assert first.log.retention_source.value == "card"

    second = svc.submit(user, deck_override.id, Rating.GOOD, deck_retention_override=0.85)
    assert second.log.effective_desired_retention == 0.85
    assert second.log.retention_source.value == "deck"

    third = svc.submit(user, preset_only.id, Rating.GOOD)
    assert third.log.effective_desired_retention == 0.9
    assert third.log.retention_source.value == "preset"


def test_retention_override_changes_interval_not_memory_state(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    deterministic = update_preset(
        uow_factory,
        user,
        preset,
        preset.with_scheduler(
            preset.scheduler.with_retention(0.9).with_fuzzing(False),
            now=now,
        ),
    )
    high = add_card(
        uow_factory,
        user,
        make_review_card(
            user,
            deterministic,
            now,
            stability=100.0,
            difficulty=5.0,
            last_review_days=10,
            retention_override=0.95,
        ),
    )
    normal = add_card(
        uow_factory,
        user,
        make_review_card(
            user,
            deterministic,
            now,
            stability=100.0,
            difficulty=5.0,
            last_review_days=10,
            retention_override=0.9,
        ),
    )
    svc = service(uow_factory, engine, now)
    high_result = svc.submit(user, high.id, Rating.GOOD)
    normal_result = svc.submit(user, normal.id, Rating.GOOD)

    assert high_result.log.scheduled_interval_days <= normal_result.log.scheduled_interval_days
    assert high_result.card.stability == pytest.approx(normal_result.card.stability)
    assert high_result.card.difficulty == pytest.approx(normal_result.card.difficulty)
    assert high_result.log.parameters_hash == normal_result.log.parameters_hash


def test_learning_grace_across_study_day_boundary(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
) -> None:
    preset, _settings = seeded
    last_review = datetime(2026, 10, 30, 2, 50, tzinfo=UTC)  # local 03:50, study day Oct 29
    review_at = datetime(2026, 10, 30, 3, 10, tzinfo=UTC)  # local 04:10, study day Oct 30
    card = Card(
        id=make_learning_card(user, preset, review_at).id,
        user_id=user,
        preset_id=preset.id,
        state=State.LEARNING,
        step=0,
        stability=2.3065,
        difficulty=5.0,
        due=datetime(2026, 10, 30, 3, 0, tzinfo=UTC),
        last_review=last_review,
        created_at=last_review,
        updated_at=last_review,
        reps=1,
    )
    add_card(uow_factory, user, card)
    result = service(uow_factory, engine, review_at).submit(user, card.id, Rating.GOOD)
    assert result.log.elapsed_study_days == 1
    assert result.log.elapsed_engine_days == 0


def test_queue_ordering_and_new_limit(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    del engine
    preset, _settings = seeded
    limited = update_preset(
        uow_factory,
        user,
        preset,
        preset.with_limits(DailyLimits(new_per_day=1), now=now),
    )
    add_card(uow_factory, user, make_learning_card(user, limited, now, due=now))
    add_card(uow_factory, user, make_review_card(user, limited, now, due=now))
    add_card(uow_factory, user, Card.new(user, limited.id, now))
    add_card(uow_factory, user, Card.new(user, limited.id, now))

    snapshot = QueueService(uow_factory, FixedClock(now)).get_queue(user)
    buckets = [item.bucket.value for item in snapshot.items]
    assert buckets == ["learning", "review", "new"]
    assert snapshot.counts.new_remaining == 1
    assert sum(1 for item in snapshot.items if item.bucket.value == "new") == 1


def test_stats_retention_and_lapses(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    first = add_card(uow_factory, user, make_review_card(user, preset, now))
    second = add_card(uow_factory, user, make_review_card(user, preset, now))
    svc = service(uow_factory, engine, now)
    svc.submit(user, first.id, Rating.GOOD)
    svc.submit(user, second.id, Rating.AGAIN)

    stats = StatsService(uow_factory, FixedClock(now))
    retention = stats.retention(user)
    assert retention.counts.total == 2
    assert retention.counts.again == 1
    assert retention.retention == pytest.approx(0.5)

    lapses = stats.lapses(user)
    assert lapses.reviews == 2
    assert lapses.lapses == 1


def test_multi_user_isolation(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    card = add_card(uow_factory, user, Card.new(user, preset.id, now))
    other = UserId(uuid4())
    other_preset = SchedulingPreset.default(other, now=now)
    with uow_factory() as uow:
        uow.presets.add(other, other_preset)
        uow.settings.save(
            UserSettings(user_id=other, timezone="UTC"),
            expected_version=0,
        )
        uow.commit()

    svc = service(uow_factory, engine, now)
    with pytest.raises(CardNotFound):
        svc.submit(other, card.id, Rating.GOOD)
    queue = QueueService(uow_factory, FixedClock(now)).get_queue(other)
    assert queue.items == ()


def test_preset_update_affects_future_logs_only(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    first = add_card(uow_factory, user, make_review_card(user, preset, now))
    svc = service(uow_factory, engine, now)
    first_result = svc.submit(user, first.id, Rating.GOOD)
    assert first_result.log.preset_version == 0

    updated = update_preset(
        uow_factory,
        user,
        preset,
        preset.with_scheduler(preset.scheduler.with_retention(0.95), now=now),
    )
    second = add_card(uow_factory, user, make_review_card(user, updated, now))
    second_result = svc.submit(user, second.id, Rating.GOOD)
    assert second_result.log.preset_version == 1
    assert second_result.log.effective_desired_retention == 0.95


def test_preset_delete_fails_when_referenced(
    uow_factory: MemoryUnitOfWorkFactory,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    add_card(uow_factory, user, Card.new(user, preset.id, now))
    with uow_factory() as uow:
        with pytest.raises(PresetInUse):
            uow.presets.delete(user, preset.id, expected_version=preset.version)
        uow.rollback()


def test_reschedule_is_noop_when_configuration_is_unchanged(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    original = add_card(uow_factory, user, Card.new(user, preset.id, now))
    svc = service(uow_factory, engine, now)
    svc.submit(user, original.id, Rating.GOOD)
    second = svc.submit(
        user,
        original.id,
        Rating.GOOD,
        at=now + timedelta(minutes=10),
    )

    rescheduled = svc.reschedule(user, original.id)
    assert rescheduled.state is second.card.state
    assert rescheduled.step == second.card.step
    assert rescheduled.stability == pytest.approx(second.card.stability)
    assert rescheduled.difficulty == pytest.approx(second.card.difficulty)
    assert rescheduled.due == second.card.due
    assert rescheduled.reps == second.card.reps
    assert rescheduled.lapses == second.card.lapses
    assert rescheduled.created_at == original.created_at
    assert rescheduled.version == second.card.version


def test_reschedule_replays_under_changed_parameters(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    original = add_card(uow_factory, user, Card.new(user, preset.id, now))
    svc = service(uow_factory, engine, now)
    svc.submit(user, original.id, Rating.GOOD)
    second = svc.submit(
        user,
        original.id,
        Rating.GOOD,
        at=now + timedelta(minutes=10),
    )

    changed = list(preset.scheduler.parameters)
    changed[2] += 0.1
    new_config = SchedulerConfig(
        parameters=tuple(changed),
        desired_retention=preset.scheduler.desired_retention,
        learning_steps=preset.scheduler.learning_steps,
        relearning_steps=preset.scheduler.relearning_steps,
        maximum_interval=preset.scheduler.maximum_interval,
        enable_fuzzing=preset.scheduler.enable_fuzzing,
    )
    update_preset(
        uow_factory,
        user,
        preset,
        preset.with_scheduler(new_config, now=now),
    )

    rescheduled = svc.reschedule(user, original.id)
    assert rescheduled.version == second.card.version + 1
    assert rescheduled.created_at == original.created_at
    assert rescheduled.reps == second.card.reps
    assert rescheduled.lapses == second.card.lapses


def test_reschedule_orders_same_timestamp_logs_by_sequence(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    original = add_card(uow_factory, user, Card.new(user, preset.id, now))
    svc = service(uow_factory, engine, now)
    svc.submit(user, original.id, Rating.GOOD, at=now)
    second = svc.submit(user, original.id, Rating.GOOD, at=now)

    # A retention-only change forces replay but leaves the parameter hash intact,
    # so strict pre-state verification remains enabled. Replay must sort the two
    # same-timestamp logs by sequence, not by their random UUIDs.
    update_preset(
        uow_factory,
        user,
        preset,
        preset.with_scheduler(preset.scheduler.with_retention(0.95), now=now),
    )
    rescheduled = svc.reschedule(user, original.id)
    assert rescheduled.version == second.card.version + 1


def test_replayer_orders_same_timestamp_logs_by_sequence(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    original = add_card(uow_factory, user, Card.new(user, preset.id, now))
    svc = service(uow_factory, engine, now)
    svc.submit(user, original.id, Rating.GOOD, at=now)
    second = svc.submit(user, original.id, Rating.GOOD, at=now)
    with uow_factory() as uow:
        logs = uow.review_logs.list_for_card(user, original.id)

    replayed = ReviewReplayer().replay(
        original,
        logs,
        preset,
        engine,
        EffectiveConfigResolver(),
        verify=True,
    )
    assert replayed.state is second.card.state
    assert replayed.step == second.card.step
    assert replayed.stability == pytest.approx(second.card.stability)
    assert replayed.difficulty == pytest.approx(second.card.difficulty)


def test_backdated_review_is_rejected(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    card = add_card(uow_factory, user, Card.new(user, preset.id, now))
    svc = service(uow_factory, engine, now)
    svc.submit(user, card.id, Rating.GOOD, at=now)
    with pytest.raises(InvalidReviewTime):
        svc.submit(
            user,
            card.id,
            Rating.GOOD,
            at=now - timedelta(minutes=1),
        )


def test_idempotency_key_is_scoped_to_card_and_rating(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    card_a = add_card(uow_factory, user, Card.new(user, preset.id, now))
    card_b = add_card(uow_factory, user, Card.new(user, preset.id, now))
    svc = service(uow_factory, engine, now)
    review_log_id = ReviewLogId(uuid4())
    svc.submit(user, card_a.id, Rating.GOOD, review_log_id=review_log_id)
    with pytest.raises(DuplicateReview):
        svc.submit(
            user,
            card_b.id,
            Rating.AGAIN,
            review_log_id=review_log_id,
        )
    with uow_factory() as uow:
        stored_b = uow.cards.get(user, card_b.id)
        assert stored_b is not None and stored_b.version == 0
        assert uow.review_logs.list_for_card(user, card_b.id) == ()


@pytest.mark.parametrize("bad_rating", [5, True, 2.0, "good"])
def test_invalid_rating_raises_validation_error(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
    bad_rating: object,
) -> None:
    preset, _settings = seeded
    card = add_card(uow_factory, user, Card.new(user, preset.id, now))
    with pytest.raises(ValidationError):
        service(uow_factory, engine, now).submit(
            user,
            card.id,
            bad_rating,  # type: ignore[arg-type]
        )


def test_daily_limit_uses_stored_study_day(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    limited = update_preset(
        uow_factory,
        user,
        preset,
        preset.with_limits(DailyLimits(new_per_day=1), now=now),
    )
    with uow_factory() as uow:
        current = uow.settings.get(user)
        assert current is not None
        uow.settings.save(
            replace(current, day_start_hour=0),
            expected_version=current.version,
        )
        uow.commit()

    first_at = datetime(2026, 10, 30, 0, 30, tzinfo=UTC)
    first = add_card(uow_factory, user, Card.new(user, limited.id, first_at))
    svc = service(uow_factory, engine, first_at)
    svc.submit(user, first.id, Rating.GOOD, at=first_at)

    with uow_factory() as uow:
        current = uow.settings.get(user)
        assert current is not None
        uow.settings.save(
            replace(current, day_start_hour=4),
            expected_version=current.version,
        )
        uow.commit()

    second_at = datetime(2026, 10, 30, 4, 0, tzinfo=UTC)
    second = add_card(uow_factory, user, Card.new(user, limited.id, second_at))
    with pytest.raises(DailyLimitExceeded):
        service(uow_factory, engine, second_at).submit(
            user,
            second.id,
            Rating.GOOD,
            at=second_at,
        )


def test_stats_forecast_deduplicates_preset_ids(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    del engine
    preset, _settings = seeded
    add_card(uow_factory, user, make_review_card(user, preset, now, due=now))
    stats = StatsService(uow_factory, FixedClock(now))
    single = stats.workload(user, preset_ids=(preset.id,), forecast_days=1)
    duplicate = stats.workload(user, preset_ids=(preset.id, preset.id), forecast_days=1)
    assert single.forecast[0].due_count == duplicate.forecast[0].due_count


def test_invalid_scheduler_config_rolls_back(
    uow_factory: MemoryUnitOfWorkFactory,
    engine: SchedulerEngine,
    seeded: tuple[SchedulingPreset, UserSettings],
    user: UserId,
    now: datetime,
) -> None:
    preset, _settings = seeded
    bad_config = SchedulerConfig(
        parameters=(-1.0, *preset.scheduler.parameters[1:]),
    )
    updated = update_preset(
        uow_factory,
        user,
        preset,
        preset.with_scheduler(bad_config, now=now),
    )
    card = add_card(uow_factory, user, make_review_card(user, updated, now))
    with pytest.raises(InvalidSchedulerConfig):
        service(uow_factory, engine, now).submit(user, card.id, Rating.GOOD)
    with uow_factory() as uow:
        stored = uow.cards.get(user, card.id)
        assert stored is not None and stored.version == 0
        assert uow.review_logs.list_for_card(user, card.id) == ()
