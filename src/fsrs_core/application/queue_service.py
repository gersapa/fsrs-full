"""Due/new queue construction with per-preset daily limits."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime

from fsrs_core.domain.card import Card
from fsrs_core.domain.dto import (
    PresetQueueCounts,
    QueueBucket,
    QueueCounts,
    QueueItem,
    QueueSnapshot,
)
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.settings import UserSettings
from fsrs_core.kernel.clock import Clock
from fsrs_core.kernel.enums import State
from fsrs_core.kernel.errors import SettingsNotFound
from fsrs_core.kernel.ids import PresetId, UserId
from fsrs_core.kernel.study_calendar import StudyCalendar, as_utc
from fsrs_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

from .queue_policy import DueFirstPolicy, QueuePolicy


class QueueService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    def _load(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        preset_ids: Collection[PresetId] | None,
    ) -> tuple[UserSettings, list[SchedulingPreset]]:
        settings = uow.settings.get(user_id)
        if settings is None:
            raise SettingsNotFound(user_id)
        presets = list(uow.presets.list_for_user(user_id))
        if preset_ids is not None:
            wanted = set(preset_ids)
            presets = [preset for preset in presets if preset.id in wanted]
        return settings, presets

    def _counts(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        calendar: StudyCalendar,
        now: datetime,
        presets: list[SchedulingPreset],
    ) -> QueueCounts:
        day = calendar.study_day(now)
        by_preset: dict[PresetId, PresetQueueCounts] = {}
        for preset in presets:
            new_introduced = uow.review_logs.count_new_introduced(
                user_id,
                preset_id=preset.id,
                study_day=day,
            )
            reviews_done = uow.review_logs.count_reviews(
                user_id,
                preset_id=preset.id,
                study_day=day,
            )
            learning_due = uow.cards.count_due_cards(
                user_id,
                now_utc=now,
                states=(State.LEARNING, State.RELEARNING),
                preset_id=preset.id,
            )
            review_due = uow.cards.count_due_cards(
                user_id,
                now_utc=now,
                states=(State.REVIEW,),
                preset_id=preset.id,
            )
            new_pending = uow.cards.count_new_cards(user_id, preset_id=preset.id)
            by_preset[preset.id] = PresetQueueCounts(
                preset_id=preset.id,
                study_day=day,
                new_introduced=new_introduced,
                reviews_done=reviews_done,
                learning_due=learning_due,
                review_due=review_due,
                new_pending=new_pending,
                new_remaining=max(0, preset.limits.new_per_day - new_introduced),
                reviews_remaining=max(0, preset.limits.reviews_per_day - reviews_done),
            )
        return QueueCounts(by_preset=by_preset)

    def _items(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        presets: list[SchedulingPreset],
        counts: QueueCounts,
        now: datetime,
        *,
        learning_limit: int,
        review_limit: int | None,
        new_limit: int | None,
    ) -> list[QueueItem]:
        items: list[QueueItem] = []
        for preset in presets:
            preset_counts = counts.by_preset[preset.id]

            learning = uow.cards.list_due_cards(
                user_id,
                now_utc=now,
                states=(State.LEARNING, State.RELEARNING),
                preset_id=preset.id,
                limit=learning_limit,
            )
            items.extend(
                QueueItem(
                    card=card,
                    preset_id=preset.id,
                    bucket=QueueBucket.LEARNING,
                    due=card.due,
                )
                for card in learning
            )

            review_cap = preset_counts.reviews_remaining
            if review_limit is not None:
                review_cap = min(review_cap, review_limit)
            if review_cap > 0:
                reviews = uow.cards.list_due_cards(
                    user_id,
                    now_utc=now,
                    states=(State.REVIEW,),
                    preset_id=preset.id,
                    limit=review_cap,
                )
                items.extend(
                    QueueItem(
                        card=card,
                        preset_id=preset.id,
                        bucket=QueueBucket.REVIEW,
                        due=card.due,
                    )
                    for card in reviews
                )

            new_cap = preset_counts.new_remaining
            if new_limit is not None:
                new_cap = min(new_cap, new_limit)
            if new_cap > 0:
                new_cards = uow.cards.list_new_cards(
                    user_id,
                    preset_id=preset.id,
                    limit=new_cap,
                )
                items.extend(
                    QueueItem(
                        card=card,
                        preset_id=preset.id,
                        bucket=QueueBucket.NEW,
                        due=card.created_at,
                    )
                    for card in new_cards
                )
        return items

    def get_counts(
        self,
        user_id: UserId,
        *,
        at: datetime | None = None,
        preset_ids: Collection[PresetId] | None = None,
    ) -> QueueCounts:
        now = as_utc(self._clock.now_utc() if at is None else at)
        with self._uow_factory() as uow:
            settings, presets = self._load(uow, user_id, preset_ids)
            return self._counts(uow, user_id, settings.calendar, now, presets)

    def get_queue(
        self,
        user_id: UserId,
        *,
        at: datetime | None = None,
        preset_ids: Collection[PresetId] | None = None,
        learning_limit: int = 100,
        review_limit: int | None = None,
        new_limit: int | None = None,
        policy: QueuePolicy | None = None,
    ) -> QueueSnapshot:
        now = as_utc(self._clock.now_utc() if at is None else at)
        chosen_policy = policy or DueFirstPolicy()
        with self._uow_factory() as uow:
            settings, presets = self._load(uow, user_id, preset_ids)
            counts = self._counts(uow, user_id, settings.calendar, now, presets)
            items = self._items(
                uow,
                user_id,
                presets,
                counts,
                now,
                learning_limit=learning_limit,
                review_limit=review_limit,
                new_limit=new_limit,
            )
            ordered = tuple(chosen_policy.order(items))
            return QueueSnapshot(items=ordered, counts=counts)

    def next_card(
        self,
        user_id: UserId,
        *,
        at: datetime | None = None,
        preset_ids: Collection[PresetId] | None = None,
        policy: QueuePolicy | None = None,
    ) -> Card | None:
        snapshot = self.get_queue(
            user_id,
            at=at,
            preset_ids=preset_ids,
            policy=policy,
            learning_limit=1,
            review_limit=1,
            new_limit=1,
        )
        return snapshot.items[0].card if snapshot.items else None
