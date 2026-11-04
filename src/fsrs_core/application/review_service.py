"""Review submission and preview."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4

from fsrs_core.domain.card import Card
from fsrs_core.domain.dto import ReviewPreview, ReviewResult
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.settings import UserSettings
from fsrs_core.kernel.clock import Clock
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import (
    CardNotFound,
    ConcurrencyConflict,
    DailyLimitExceeded,
    DuplicateReview,
    InvalidReviewTime,
    PresetNotFound,
    SettingsNotFound,
    ValidationError,
)
from fsrs_core.kernel.ids import CardId, ReviewLogId, UserId
from fsrs_core.kernel.study_calendar import StudyCalendar, as_utc
from fsrs_core.ports.repositories import DailySlotKind
from fsrs_core.ports.scheduler_engine import SchedulerEngine
from fsrs_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

from .due_policy import apply_due_policy
from .effective_config import EffectiveConfigResolver
from .replay import ReviewReplayer


def _coerce_rating(value: object) -> Rating:
    """Accept only Rating members or plain integers 1-4.

    Rejects booleans and floats, which ``Rating(...)`` would otherwise coerce
    (``True`` -> AGAIN, ``2.0`` -> HARD), and raises the kernel's ValidationError
    instead of a bare builtin ValueError.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"rating must be a Rating value 1-4, got {value!r}")
    try:
        return Rating(value)
    except ValueError as exc:
        raise ValidationError(f"rating must be between 1 and 4, got {value!r}") from exc


def _elapsed_days(card: Card, at: datetime, calendar: StudyCalendar) -> tuple[int, int]:
    if card.state is State.NEW or card.last_review is None:
        return 0, 0
    study_days = calendar.elapsed_study_days(card.last_review, at)
    if card.state in (State.LEARNING, State.RELEARNING):
        real_elapsed = at - card.last_review
        engine_days = 0 if real_elapsed < timedelta(days=1) else study_days
        return study_days, engine_days
    return study_days, study_days


def _offset_minutes(at: datetime, calendar: StudyCalendar) -> int:
    offset = at.astimezone(calendar.tz).utcoffset()
    return 0 if offset is None else int(offset.total_seconds() // 60)


def _close(left: float | None, right: float) -> bool:
    return left is not None and abs(left - right) <= 1e-9


def _card_matches_log(card: Card, log: ReviewLog) -> bool:
    return (
        card.state is log.state_after
        and card.step == log.step_after
        and _close(card.stability, log.stability_after)
        and _close(card.difficulty, log.difficulty_after)
    )


class ReviewService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        engine: SchedulerEngine,
        clock: Clock,
        resolver: EffectiveConfigResolver | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._engine = engine
        self._clock = clock
        self._resolver = resolver or EffectiveConfigResolver()

    def _load_context(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        card_id: CardId,
    ) -> tuple[Card, SchedulingPreset, UserSettings]:
        card = uow.cards.get(user_id, card_id)
        if card is None:
            raise CardNotFound(card_id)
        settings = uow.settings.get(user_id)
        if settings is None:
            raise SettingsNotFound(user_id)
        preset = uow.presets.get(user_id, card.preset_id)
        if preset is None:
            raise PresetNotFound(card.preset_id)
        return card, preset, settings

    def submit(
        self,
        user_id: UserId,
        card_id: CardId,
        rating: Rating,
        *,
        expected_version: int | None = None,
        at: datetime | None = None,
        duration_ms: int | None = None,
        review_log_id: ReviewLogId | None = None,
        deck_retention_override: float | None = None,
    ) -> ReviewResult:
        rating = _coerce_rating(rating)
        review_at = as_utc(self._clock.now_utc() if at is None else at)

        with self._uow_factory() as uow:
            if review_log_id is not None:
                existing = uow.review_logs.get(user_id, review_log_id)
                if existing is not None:
                    if existing.card_id != card_id or existing.rating != rating:
                        raise DuplicateReview(review_log_id)
                    card = uow.cards.get(user_id, existing.card_id)
                    if card is None:
                        raise CardNotFound(existing.card_id)
                    return ReviewResult(card=card, log=existing)

            card, preset, settings = self._load_context(uow, user_id, card_id)
            if card.last_review is not None and review_at < card.last_review:
                raise InvalidReviewTime(
                    f"review time {review_at.isoformat()} is before the card's "
                    f"last review {card.last_review.isoformat()}"
                )
            expected = card.version if expected_version is None else expected_version
            if card.version != expected:
                raise ConcurrencyConflict(expected, card.version)

            calendar = settings.calendar
            effective = self._resolver.resolve(preset, card, deck_retention_override)
            study_days, engine_days = _elapsed_days(card, review_at, calendar)

            slot_kind: DailySlotKind | None
            if card.state is State.NEW:
                slot_kind = DailySlotKind.NEW
                limit = preset.limits.new_per_day
            elif card.state is State.REVIEW:
                slot_kind = DailySlotKind.REVIEW
                limit = preset.limits.reviews_per_day
            else:
                slot_kind = None
                limit = 0

            study_day = calendar.study_day(review_at)
            if slot_kind is not None:
                if not uow.review_logs.claim_daily_slot(
                    user_id,
                    preset_id=preset.id,
                    kind=slot_kind,
                    study_day=study_day,
                    limit=limit,
                ):
                    raise DailyLimitExceeded(slot_kind.value, limit, limit)

            outcome = self._engine.review(
                card,
                rating,
                review_at,
                study_days,
                engine_days,
                effective.scheduler,
                duration_ms=duration_ms,
            )
            due = apply_due_policy(outcome, calendar, review_at)

            new_card = replace(
                card,
                state=outcome.state_after,
                step=outcome.step_after,
                stability=outcome.stability_after,
                difficulty=outcome.difficulty_after,
                due=due,
                last_review=review_at,
                updated_at=review_at,
                reps=card.reps + 1,
                lapses=card.lapses
                + (1 if rating is Rating.AGAIN and card.state is State.REVIEW else 0),
            )
            saved = uow.cards.save(user_id, new_card, expected_version=card.version)

            log = ReviewLog(
                id=review_log_id or ReviewLogId(uuid4()),
                user_id=user_id,
                card_id=card.id,
                preset_id=preset.id,
                preset_version=preset.version,
                sequence=card.reps,
                parameters_hash=effective.scheduler.parameters_hash,
                rating=rating,
                review_time=review_at,
                study_day=study_day,
                timezone=settings.timezone,
                day_start_hour=settings.day_start_hour,
                utc_offset_minutes=_offset_minutes(review_at, calendar),
                elapsed_study_days=study_days,
                elapsed_engine_days=engine_days,
                effective_desired_retention=effective.desired_retention,
                retention_source=effective.retention_source,
                state_before=card.state,
                step_before=card.step,
                stability_before=card.stability,
                difficulty_before=card.difficulty,
                state_after=outcome.state_after,
                step_after=outcome.step_after,
                stability_after=outcome.stability_after,
                difficulty_after=outcome.difficulty_after,
                scheduled_interval_days=(
                    outcome.interval_days if outcome.state_after is State.REVIEW else 0
                ),
                scheduled_interval_seconds=int((due - review_at).total_seconds()),
                duration_ms=duration_ms,
                created_at=review_at,
            )
            uow.review_logs.add(user_id, log)
            uow.commit()
            return ReviewResult(card=saved, log=log)

    def preview(
        self,
        user_id: UserId,
        card_id: CardId,
        *,
        at: datetime | None = None,
        deck_retention_override: float | None = None,
    ) -> ReviewPreview:
        review_at = as_utc(self._clock.now_utc() if at is None else at)
        with self._uow_factory() as uow:
            card, preset, settings = self._load_context(uow, user_id, card_id)
            calendar = settings.calendar
            effective = self._resolver.resolve(preset, card, deck_retention_override)
            study_days, engine_days = _elapsed_days(card, review_at, calendar)
            outcomes = self._engine.preview(
                card,
                review_at,
                study_days,
                engine_days,
                effective.scheduler,
            )
            retrievability = self._engine.retrievability(
                card,
                review_at,
                engine_days,
                effective.scheduler,
            )
            return ReviewPreview(
                card_id=card.id,
                effective_desired_retention=effective.desired_retention,
                retention_source=effective.retention_source,
                retrievability=retrievability,
                outcomes=outcomes,
            )

    def get_retrievability(
        self,
        user_id: UserId,
        card_id: CardId,
        *,
        at: datetime | None = None,
        deck_retention_override: float | None = None,
    ) -> float:
        review_at = as_utc(self._clock.now_utc() if at is None else at)
        with self._uow_factory() as uow:
            card, preset, settings = self._load_context(uow, user_id, card_id)
            effective = self._resolver.resolve(preset, card, deck_retention_override)
            _, engine_days = _elapsed_days(card, review_at, settings.calendar)
            return self._engine.retrievability(
                card,
                review_at,
                engine_days,
                effective.scheduler,
            )

    def reschedule(
        self,
        user_id: UserId,
        card_id: CardId,
        *,
        deck_retention_override: float | None = None,
    ) -> Card:
        """Recompute a card's due date after a configuration change.

        If the preset version and effective retention have not changed since the
        last review, this is a no-op. Otherwise the history is replayed under the
        current configuration, without requiring intermediate states to match the
        stored logs (they legitimately differ when the preset changes). The result
        is deterministic: reschedule does not apply interval fuzz.
        """
        with self._uow_factory() as uow:
            card, preset, _settings = self._load_context(uow, user_id, card_id)
            logs = sorted(
                uow.review_logs.list_for_card(user_id, card.id, ascending=True),
                key=lambda log: (log.review_time, log.sequence, log.id),
            )
            if not logs:
                return card

            effective = self._resolver.resolve(preset, card, deck_retention_override)
            unchanged = (
                all(log.preset_version == preset.version for log in logs)
                and logs[-1].effective_desired_retention == effective.desired_retention
                and _card_matches_log(card, logs[-1])
            )
            if unchanged:
                return card

            # Any preset update (weights, retention, steps, max interval) can change
            # intermediate states, so only verify when every log was produced by
            # the current preset version.
            verify = all(log.preset_version == preset.version for log in logs)
            replayed = ReviewReplayer().replay(
                card,
                logs,
                preset,
                self._engine,
                self._resolver,
                deck_retention_override=deck_retention_override,
                verify=verify,
                fuzzing=False,
            )
            saved = uow.cards.save(user_id, replayed, expected_version=card.version)
            uow.commit()
            return saved
