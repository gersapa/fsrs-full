"""In-memory repository implementations."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from itertools import pairwise

from fsrs_core.domain.card import Card
from fsrs_core.domain.dto import LapseCounts, RatingCounts
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.settings import UserSettings
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import (
    CardNotFound,
    ConcurrencyConflict,
    DuplicateReview,
    PresetInUse,
    PresetNotFound,
    ValidationError,
)
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_day import StudyDay
from fsrs_core.ports.repositories import DailySlotKind

from .store import MemoryStore, SlotKey

_MAX_INTERVAL_BIN = 2**31 - 1


def _in_day_range(day: StudyDay, from_day: StudyDay, to_day: StudyDay) -> bool:
    return from_day.value <= day.value <= to_day.value


def _matches_preset(preset_id: PresetId, preset_ids: Collection[PresetId] | None) -> bool:
    return preset_ids is None or preset_id in preset_ids


def _bin_interval(days: int, edges: Sequence[int]) -> tuple[int, int]:
    if days < edges[0]:
        return (0, edges[0])
    for low, high in pairwise(edges):
        if low <= days < high:
            return (low, high)
    return (edges[-1], _MAX_INTERVAL_BIN)


def _require_preset_for_user(
    store: MemoryStore,
    user_id: UserId,
    preset_id: PresetId,
) -> SchedulingPreset:
    preset = store.presets.get(preset_id)
    if preset is None or preset.user_id != user_id:
        raise PresetNotFound(preset_id)
    return preset


class MemoryCardRepository:
    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    def get(self, user_id: UserId, card_id: CardId) -> Card | None:
        with self._store.lock:
            card = self._store.cards.get(card_id)
            if card is None or card.user_id != user_id:
                return None
            return card

    def add(self, user_id: UserId, card: Card) -> None:
        with self._store.lock:
            if card.user_id != user_id:
                raise ValidationError("card does not belong to this user")
            _require_preset_for_user(self._store, user_id, card.preset_id)
            if card.id in self._store.cards:
                raise ValidationError(f"card already exists: {card.id}")
            self._store.cards[card.id] = card

    def save(self, user_id: UserId, card: Card, *, expected_version: int) -> Card:
        with self._store.lock:
            existing = self._store.cards.get(card.id)
            if existing is None or existing.user_id != user_id:
                raise CardNotFound(card.id)
            if card.user_id != user_id:
                raise ValidationError("card does not belong to this user")
            _require_preset_for_user(self._store, user_id, card.preset_id)
            if existing.version != expected_version:
                raise ConcurrencyConflict(expected_version, existing.version)
            saved = replace(card, version=expected_version + 1)
            self._store.cards[card.id] = saved
            return saved

    def list_due_cards(
        self,
        user_id: UserId,
        *,
        now_utc: datetime,
        states: Collection[State],
        preset_id: PresetId | None = None,
        limit: int,
        after: tuple[datetime, CardId] | None = None,
    ) -> Sequence[Card]:
        with self._store.lock:
            cards = [
                card
                for card in self._store.cards.values()
                if card.user_id == user_id
                and card.state in states
                and card.due <= now_utc
                and (preset_id is None or card.preset_id == preset_id)
            ]
            cards.sort(key=lambda card: (card.due, card.id))
            if after is not None:
                cards = [card for card in cards if (card.due, card.id) > after]
            return tuple(cards[:limit])

    def list_new_cards(
        self,
        user_id: UserId,
        *,
        preset_id: PresetId | None = None,
        limit: int,
        after: tuple[datetime, CardId] | None = None,
    ) -> Sequence[Card]:
        with self._store.lock:
            cards = [
                card
                for card in self._store.cards.values()
                if card.user_id == user_id
                and card.state is State.NEW
                and (preset_id is None or card.preset_id == preset_id)
            ]
            cards.sort(key=lambda card: (card.created_at, card.id))
            if after is not None:
                cards = [card for card in cards if (card.created_at, card.id) > after]
            return tuple(cards[:limit])

    def count_due_cards(
        self,
        user_id: UserId,
        *,
        now_utc: datetime,
        states: Collection[State],
        preset_id: PresetId | None = None,
    ) -> int:
        with self._store.lock:
            return sum(
                1
                for card in self._store.cards.values()
                if card.user_id == user_id
                and card.state in states
                and card.due <= now_utc
                and (preset_id is None or card.preset_id == preset_id)
            )

    def count_due_between(
        self,
        user_id: UserId,
        *,
        start_utc: datetime,
        end_utc: datetime,
        states: Collection[State],
        preset_id: PresetId | None = None,
    ) -> int:
        with self._store.lock:
            return sum(
                1
                for card in self._store.cards.values()
                if card.user_id == user_id
                and card.state in states
                and start_utc <= card.due < end_utc
                and (preset_id is None or card.preset_id == preset_id)
            )

    def count_new_cards(self, user_id: UserId, *, preset_id: PresetId | None = None) -> int:
        with self._store.lock:
            return sum(
                1
                for card in self._store.cards.values()
                if card.user_id == user_id
                and card.state is State.NEW
                and (preset_id is None or card.preset_id == preset_id)
            )

    def delete(self, user_id: UserId, card_id: CardId, *, expected_version: int) -> None:
        with self._store.lock:
            existing = self._store.cards.get(card_id)
            if existing is None or existing.user_id != user_id:
                raise CardNotFound(card_id)
            if existing.version != expected_version:
                raise ConcurrencyConflict(expected_version, existing.version)
            del self._store.cards[card_id]


class MemoryReviewLogRepository:
    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    def add(self, user_id: UserId, log: ReviewLog) -> None:
        with self._store.lock:
            if log.user_id != user_id:
                raise ValidationError("review log does not belong to this user")
            if log.id in self._store.review_logs:
                raise DuplicateReview(log.id)
            self._store.review_logs[log.id] = log

    def get(self, user_id: UserId, log_id: ReviewLogId) -> ReviewLog | None:
        with self._store.lock:
            log = self._store.review_logs.get(log_id)
            if log is None or log.user_id != user_id:
                return None
            return log

    def list_for_card(
        self,
        user_id: UserId,
        card_id: CardId,
        *,
        ascending: bool = True,
        limit: int | None = None,
        after: tuple[datetime, ReviewLogId] | None = None,
    ) -> Sequence[ReviewLog]:
        with self._store.lock:
            logs = [
                log
                for log in self._store.review_logs.values()
                if log.user_id == user_id and log.card_id == card_id
            ]
            logs.sort(key=lambda log: (log.review_time, log.id), reverse=not ascending)
            if after is not None:
                if ascending:
                    logs = [log for log in logs if (log.review_time, log.id) > after]
                else:
                    logs = [log for log in logs if (log.review_time, log.id) < after]
            if limit is not None:
                logs = logs[:limit]
            return tuple(logs)

    def list_for_user(
        self,
        user_id: UserId,
        *,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        preset_ids: Collection[PresetId] | None = None,
        states_before: Collection[State] | None = None,
        limit: int | None = None,
        after: tuple[datetime, ReviewLogId] | None = None,
    ) -> Sequence[ReviewLog]:
        with self._store.lock:
            logs = [
                log
                for log in self._store.review_logs.values()
                if log.user_id == user_id
                and (start_utc is None or log.review_time >= start_utc)
                and (end_utc is None or log.review_time < end_utc)
                and _matches_preset(log.preset_id, preset_ids)
                and (states_before is None or log.state_before in states_before)
            ]
            logs.sort(key=lambda log: (log.review_time, log.id))
            if after is not None:
                logs = [log for log in logs if (log.review_time, log.id) > after]
            if limit is not None:
                logs = logs[:limit]
            return tuple(logs)

    def count_new_introduced(
        self,
        user_id: UserId,
        *,
        preset_id: PresetId,
        study_day: StudyDay,
    ) -> int:
        with self._store.lock:
            return sum(
                1
                for log in self._store.review_logs.values()
                if log.user_id == user_id
                and log.preset_id == preset_id
                and log.state_before is State.NEW
                and log.study_day == study_day
            )

    def count_reviews(
        self,
        user_id: UserId,
        *,
        preset_id: PresetId,
        study_day: StudyDay,
    ) -> int:
        with self._store.lock:
            return sum(
                1
                for log in self._store.review_logs.values()
                if log.user_id == user_id
                and log.preset_id == preset_id
                and log.state_before is State.REVIEW
                and log.study_day == study_day
            )

    def claim_daily_slot(
        self,
        user_id: UserId,
        *,
        preset_id: PresetId,
        kind: DailySlotKind,
        study_day: StudyDay,
        limit: int,
    ) -> bool:
        state = State.NEW if kind is DailySlotKind.NEW else State.REVIEW
        key: SlotKey = (user_id, preset_id, kind, study_day)
        with self._store.lock:
            used = sum(
                1
                for log in self._store.review_logs.values()
                if log.user_id == user_id
                and log.preset_id == preset_id
                and log.state_before is state
                and log.study_day == study_day
            )
            reserved = self._store.reservations.get(key, 0)
            if used + reserved >= limit:
                return False
            self._store.reservations[key] = reserved + 1
            return True

    def retention_counts(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
        include_learning: bool = False,
    ) -> RatingCounts:
        with self._store.lock:
            counts = {rating: 0 for rating in Rating}
            for log in self._store.review_logs.values():
                if log.user_id != user_id:
                    continue
                if not _matches_preset(log.preset_id, preset_ids):
                    continue
                if not _in_day_range(log.study_day, from_day, to_day):
                    continue
                if not include_learning and log.state_before is not State.REVIEW:
                    continue
                counts[log.rating] += 1
            return RatingCounts(
                again=counts[Rating.AGAIN],
                hard=counts[Rating.HARD],
                good=counts[Rating.GOOD],
                easy=counts[Rating.EASY],
            )

    def count_by_day(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
    ) -> Mapping[StudyDay, int]:
        with self._store.lock:
            totals: dict[StudyDay, int] = {}
            for log in self._store.review_logs.values():
                if (
                    log.user_id == user_id
                    and _matches_preset(log.preset_id, preset_ids)
                    and _in_day_range(log.study_day, from_day, to_day)
                ):
                    totals[log.study_day] = totals.get(log.study_day, 0) + 1
            return dict(sorted(totals.items()))

    def duration_ms_by_day(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
    ) -> Mapping[StudyDay, int]:
        with self._store.lock:
            totals: dict[StudyDay, int] = {}
            for log in self._store.review_logs.values():
                if (
                    log.user_id == user_id
                    and _matches_preset(log.preset_id, preset_ids)
                    and _in_day_range(log.study_day, from_day, to_day)
                ):
                    totals[log.study_day] = totals.get(log.study_day, 0) + (
                        log.duration_ms or 0
                    )
            return dict(sorted(totals.items()))

    def interval_histogram(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
        edges_days: Sequence[int],
    ) -> Mapping[tuple[int, int], int]:
        if not edges_days or list(edges_days) != sorted(set(edges_days)):
            raise ValidationError("edges_days must be a sorted, unique, non-empty sequence")
        with self._store.lock:
            bins: dict[tuple[int, int], int] = {}
            for log in self._store.review_logs.values():
                if (
                    log.user_id == user_id
                    and _matches_preset(log.preset_id, preset_ids)
                    and _in_day_range(log.study_day, from_day, to_day)
                    and log.scheduled_interval_days > 0
                ):
                    key = _bin_interval(log.scheduled_interval_days, edges_days)
                    bins[key] = bins.get(key, 0) + 1
            return dict(sorted(bins.items()))

    def lapse_counts(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
    ) -> LapseCounts:
        with self._store.lock:
            reviews = 0
            lapses = 0
            for log in self._store.review_logs.values():
                if (
                    log.user_id == user_id
                    and _matches_preset(log.preset_id, preset_ids)
                    and _in_day_range(log.study_day, from_day, to_day)
                    and log.state_before is State.REVIEW
                ):
                    reviews += 1
                    if log.rating is Rating.AGAIN:
                        lapses += 1
            return LapseCounts(reviews=reviews, lapses=lapses)


class MemoryPresetRepository:
    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    def get(self, user_id: UserId, preset_id: PresetId) -> SchedulingPreset | None:
        with self._store.lock:
            preset = self._store.presets.get(preset_id)
            if preset is None or preset.user_id != user_id:
                return None
            return preset

    def list_for_user(self, user_id: UserId) -> Sequence[SchedulingPreset]:
        with self._store.lock:
            presets = [
                preset
                for preset in self._store.presets.values()
                if preset.user_id == user_id
            ]
            presets.sort(key=lambda preset: (preset.created_at, preset.id))
            return tuple(presets)

    def add(self, user_id: UserId, preset: SchedulingPreset) -> None:
        with self._store.lock:
            if preset.user_id != user_id:
                raise ValidationError("preset does not belong to this user")
            if preset.id in self._store.presets:
                raise ValidationError(f"preset already exists: {preset.id}")
            self._store.presets[preset.id] = preset

    def save(
        self,
        user_id: UserId,
        preset: SchedulingPreset,
        *,
        expected_version: int,
    ) -> SchedulingPreset:
        with self._store.lock:
            existing = self._store.presets.get(preset.id)
            if existing is None or existing.user_id != user_id:
                raise PresetNotFound(preset.id)
            if preset.user_id != user_id:
                raise ValidationError("preset does not belong to this user")
            if existing.version != expected_version:
                raise ConcurrencyConflict(expected_version, existing.version)
            saved = replace(preset, version=expected_version + 1)
            self._store.presets[preset.id] = saved
            return saved

    def delete(self, user_id: UserId, preset_id: PresetId, *, expected_version: int) -> None:
        with self._store.lock:
            existing = self._store.presets.get(preset_id)
            if existing is None or existing.user_id != user_id:
                raise PresetNotFound(preset_id)
            if existing.version != expected_version:
                raise ConcurrencyConflict(expected_version, existing.version)
            referenced = sum(
                1
                for card in self._store.cards.values()
                if card.preset_id == preset_id
            )
            if referenced:
                raise PresetInUse(preset_id, referenced)
            del self._store.presets[preset_id]


class MemoryUserSettingsRepository:
    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    def get(self, user_id: UserId) -> UserSettings | None:
        with self._store.lock:
            return self._store.settings.get(user_id)

    def save(self, settings: UserSettings, *, expected_version: int) -> UserSettings:
        with self._store.lock:
            existing = self._store.settings.get(settings.user_id)
            if existing is None:
                if expected_version != 0:
                    raise ConcurrencyConflict(expected_version, 0)
                saved = replace(settings, version=1)
            else:
                if existing.version != expected_version:
                    raise ConcurrencyConflict(expected_version, existing.version)
                saved = replace(settings, version=expected_version + 1)
            self._store.settings[settings.user_id] = saved
            return saved
