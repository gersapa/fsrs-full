"""Reusable repository/UoW contract suite.

The future DB module should run :func:`run_store_contract` against its real
adapter. The suite avoids pytest imports so it can be used from any test runner;
failures raise :class:`AssertionError`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fsrs_core.domain.card import Card
from fsrs_core.domain.overrides import RetentionSource
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.settings import UserSettings
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import (
    ConcurrencyConflict,
    DuplicateReview,
    PresetInUse,
    PresetNotFound,
    ValidationError,
)
from fsrs_core.kernel.ids import CardId, ReviewLogId, UserId
from fsrs_core.kernel.study_day import StudyDay
from fsrs_core.ports.repositories import DailySlotKind

from .harness import StoreHarness

NOW = datetime(2026, 10, 30, 9, 0, tzinfo=UTC)
DAY = StudyDay(NOW.date())


def _expect(exc_type: type[BaseException], fn: Callable[[], object]) -> None:
    try:
        fn()
    except exc_type:
        return
    except Exception as exc:  # noqa: BLE001 - contract harness reports the mismatch
        raise AssertionError(f"expected {exc_type.__name__}, got {type(exc).__name__}") from exc
    raise AssertionError(f"expected {exc_type.__name__}, nothing was raised")


def _review_card(
    user: UserId,
    preset: SchedulingPreset,
    *,
    due: datetime,
    created_at: datetime = NOW,
    card_id: CardId | None = None,
) -> Card:
    return Card(
        id=card_id or CardId(uuid4()),
        user_id=user,
        preset_id=preset.id,
        state=State.REVIEW,
        step=None,
        stability=10.0,
        difficulty=5.0,
        due=due,
        last_review=due - timedelta(days=10),
        created_at=created_at,
        updated_at=created_at,
        reps=5,
    )


def _log(
    user: UserId,
    preset: SchedulingPreset,
    card: Card,
    *,
    log_id: ReviewLogId | None = None,
    at: datetime = NOW,
    sequence: int = 0,
) -> ReviewLog:
    return ReviewLog(
        id=log_id or ReviewLogId(uuid4()),
        user_id=user,
        card_id=card.id,
        preset_id=preset.id,
        preset_version=preset.version,
        sequence=sequence,
        parameters_hash="contract",
        rating=Rating.GOOD,
        review_time=at,
        study_day=StudyDay(at.date()),
        timezone="UTC",
        day_start_hour=4,
        utc_offset_minutes=0,
        elapsed_study_days=0,
        elapsed_engine_days=0,
        effective_desired_retention=0.9,
        retention_source=RetentionSource.PRESET,
        state_before=State.NEW,
        step_before=0,
        stability_before=None,
        difficulty_before=None,
        state_after=State.LEARNING,
        step_after=1,
        stability_after=2.3,
        difficulty_after=5.0,
        scheduled_interval_days=0,
        scheduled_interval_seconds=600,
        duration_ms=None,
        created_at=at,
    )


def _review_log(
    user: UserId,
    preset: SchedulingPreset,
    card: Card,
    *,
    log_id: ReviewLogId | None = None,
    at: datetime = NOW + timedelta(minutes=1),
    sequence: int = 1,
    rating: Rating = Rating.GOOD,
    duration_ms: int | None = 1000,
    interval_days: int = 10,
) -> ReviewLog:
    return ReviewLog(
        id=log_id or ReviewLogId(uuid4()),
        user_id=user,
        card_id=card.id,
        preset_id=preset.id,
        preset_version=preset.version,
        sequence=sequence,
        parameters_hash="contract",
        rating=rating,
        review_time=at,
        study_day=StudyDay(at.date()),
        timezone="UTC",
        day_start_hour=4,
        utc_offset_minutes=0,
        elapsed_study_days=1,
        elapsed_engine_days=1,
        effective_desired_retention=0.9,
        retention_source=RetentionSource.PRESET,
        state_before=State.REVIEW,
        step_before=None,
        stability_before=10.0,
        difficulty_before=5.0,
        state_after=State.REVIEW,
        step_after=None,
        stability_after=20.0,
        difficulty_after=5.0,
        scheduled_interval_days=interval_days,
        scheduled_interval_seconds=interval_days * 86400,
        duration_ms=duration_ms,
        created_at=at,
    )


def run_store_contract(harness: StoreHarness) -> None:
    harness.reset()
    user1 = harness.new_user()
    user2 = harness.new_user()
    preset = SchedulingPreset.default(user1, now=NOW)
    settings = UserSettings(user_id=user1, timezone="UTC")

    with harness.uow() as uow:
        uow.presets.add(user1, preset)
        uow.settings.save(settings, expected_version=0)
        uow.commit()

    # Preset/settings lookup and user isolation.
    with harness.uow() as uow:
        assert uow.presets.get(user1, preset.id) == preset
        assert uow.presets.get(user2, preset.id) is None
        assert uow.presets.list_for_user(user1) == (preset,)
        assert uow.presets.list_for_user(user2) == ()
        loaded_settings = uow.settings.get(user1)
        assert loaded_settings is not None and loaded_settings.version == 1
        assert uow.settings.get(user2) is None
        _expect(
            ConcurrencyConflict,
            lambda: uow.settings.save(settings, expected_version=0),
        )
        uow.rollback()

    # Card CRUD, user isolation, and optimistic locking.
    card = Card.new(user1, preset.id, NOW)
    with harness.uow() as uow:
        uow.cards.add(user1, card)
        uow.commit()

    with harness.uow() as uow:
        assert uow.cards.get(user1, card.id) == card
        assert uow.cards.get(user2, card.id) is None
        _expect(
            ConcurrencyConflict,
            lambda: uow.cards.save(
                user1,
                replace(card, updated_at=NOW + timedelta(minutes=1)),
                expected_version=99,
            ),
        )
        uow.rollback()

    with harness.uow() as uow:
        saved = uow.cards.save(user1, card, expected_version=0)
        assert saved.version == 1
        uow.commit()

    # Rollback leaves nothing behind.
    rolled_back = Card.new(user1, preset.id, NOW + timedelta(minutes=1))
    try:
        with harness.uow() as uow:
            uow.cards.add(user1, rolled_back)
            raise RuntimeError("contract rollback")
    except RuntimeError:
        pass
    with harness.uow() as uow:
        assert uow.cards.get(user1, rolled_back.id) is None

    # A card cannot reference another user's preset.
    foreign_card = Card.new(user2, preset.id, NOW)
    with harness.uow() as uow:
        _expect(PresetNotFound, lambda: uow.cards.add(user2, foreign_card))
        _expect(
            PresetNotFound,
            lambda: uow.presets.delete(user2, preset.id, expected_version=0),
        )
        uow.rollback()

    # Due and new ordering, counts, and instant-range forecasts.
    early = _review_card(user1, preset, due=NOW - timedelta(hours=2))
    late = _review_card(user1, preset, due=NOW - timedelta(hours=1))
    new_early = Card.new(user1, preset.id, NOW + timedelta(minutes=1))
    new_late = Card.new(user1, preset.id, NOW + timedelta(minutes=2))
    with harness.uow() as uow:
        for item in (early, late, new_early, new_late):
            uow.cards.add(user1, item)
        uow.commit()

    with harness.uow() as uow:
        due_cards = uow.cards.list_due_cards(
            user1,
            now_utc=NOW,
            states=(State.REVIEW,),
            limit=10,
        )
        assert [item.id for item in due_cards] == [early.id, late.id]
        assert uow.cards.count_due_cards(user1, now_utc=NOW, states=(State.REVIEW,)) == 2
        assert (
            uow.cards.count_due_between(
                user1,
                start_utc=NOW - timedelta(hours=3),
                end_utc=NOW + timedelta(hours=1),
                states=(State.REVIEW,),
            )
            == 2
        )
        new_cards = uow.cards.list_new_cards(user1, limit=10)
        assert [item.id for item in new_cards] == [card.id, new_early.id, new_late.id]
        assert uow.cards.count_new_cards(user1) == 3

    # Daily-slot claims are atomic, keyed by stored study_day, and rollback-safe.
    with harness.uow() as uow:
        first = uow.review_logs.claim_daily_slot(
            user1,
            preset_id=preset.id,
            kind=DailySlotKind.NEW,
            study_day=DAY,
            limit=1,
        )
        second = uow.review_logs.claim_daily_slot(
            user1,
            preset_id=preset.id,
            kind=DailySlotKind.NEW,
            study_day=DAY,
            limit=1,
        )
        assert first is True
        assert second is False
        uow.rollback()
    with harness.uow() as uow:
        released = uow.review_logs.claim_daily_slot(
            user1,
            preset_id=preset.id,
            kind=DailySlotKind.NEW,
            study_day=DAY,
            limit=1,
        )
        assert released is True
        uow.rollback()

    # Review logs: append-only, unique IDs, user isolation, ordering, aggregates.
    log_new = _log(user1, preset, new_early, sequence=0)
    log_review = _review_log(user1, preset, new_early, sequence=1)
    with harness.uow() as uow:
        uow.review_logs.add(user1, log_new)
        uow.review_logs.add(user1, log_review)
        uow.commit()

    with harness.uow() as uow:
        assert uow.review_logs.get(user1, log_new.id) == log_new
        assert uow.review_logs.get(user2, log_new.id) is None
        _expect(DuplicateReview, lambda: uow.review_logs.add(user1, log_new))
        _expect(ValidationError, lambda: uow.review_logs.add(user2, log_new))
        uow.rollback()

    with harness.uow() as uow:
        assert uow.review_logs.count_new_introduced(
            user1,
            preset_id=preset.id,
            study_day=DAY,
        ) == 1
        assert uow.review_logs.count_reviews(
            user1,
            preset_id=preset.id,
            study_day=DAY,
        ) == 1
        assert [
            log.id for log in uow.review_logs.list_for_card(user1, new_early.id)
        ] == [log_new.id, log_review.id]
        assert [
            log.id
            for log in uow.review_logs.list_for_user(
                user1,
                preset_ids=(preset.id,),
                states_before=(State.REVIEW,),
            )
        ] == [log_review.id]
        assert [
            log.id
            for log in uow.review_logs.list_for_user(
                user1,
                preset_ids=(preset.id,),
                after=(log_new.review_time, log_new.id),
            )
        ] == [log_review.id]
        assert uow.review_logs.list_for_user(user1, preset_ids=()) == ()
        assert uow.review_logs.retention_counts(
            user1,
            from_day=DAY,
            to_day=DAY,
            include_learning=True,
        ).total == 2
        assert uow.review_logs.retention_counts(
            user1,
            from_day=DAY,
            to_day=DAY,
        ).total == 1
        assert uow.review_logs.count_by_day(user1, from_day=DAY, to_day=DAY)[DAY] == 2
        assert uow.review_logs.duration_ms_by_day(
            user1,
            from_day=DAY,
            to_day=DAY,
        )[DAY] == 1000
        assert uow.review_logs.interval_histogram(
            user1,
            from_day=DAY,
            to_day=DAY,
            edges_days=(1, 5, 10, 20),
        ) == {(10, 20): 1}
        lapses = uow.review_logs.lapse_counts(user1, from_day=DAY, to_day=DAY)
        assert lapses.reviews == 1
        assert lapses.lapses == 0

    # Preset updates use optimistic locking and bump the stored version.
    with harness.uow() as uow:
        updated = uow.presets.save(
            user1,
            replace(preset, name="Renamed"),
            expected_version=0,
        )
        assert updated.version == 1
        uow.commit()

    with harness.uow() as uow:
        loaded = uow.presets.get(user1, preset.id)
        assert loaded is not None and loaded.name == "Renamed" and loaded.version == 1
        _expect(
            ConcurrencyConflict,
            lambda: uow.presets.save(
                user1,
                replace(preset, name="Stale"),
                expected_version=0,
            ),
        )
        uow.rollback()

    # Preset deletion is blocked while cards reference it.
    with harness.uow() as uow:
        _expect(
            PresetInUse,
            lambda: uow.presets.delete(user1, preset.id, expected_version=1),
        )
        uow.rollback()
