"""Persistence ports. The separate DB module implements these."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from fsrs_core.domain.card import Card
from fsrs_core.domain.dto import LapseCounts, RatingCounts
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.settings import UserSettings
from fsrs_core.kernel.enums import State
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_day import StudyDay


class DailySlotKind(StrEnum):
    NEW = "new"
    REVIEW = "review"


class CardRepository(Protocol):
    def get(self, user_id: UserId, card_id: CardId) -> Card | None: ...

    def add(self, user_id: UserId, card: Card) -> None: ...

    def save(self, user_id: UserId, card: Card, *, expected_version: int) -> Card:
        """Compare-and-set save. Returns the card with version incremented."""
        ...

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
        """Cards whose due <= now, ordered by (due, card_id)."""
        ...

    def list_new_cards(
        self,
        user_id: UserId,
        *,
        preset_id: PresetId | None = None,
        limit: int,
        after: tuple[datetime, CardId] | None = None,
    ) -> Sequence[Card]:
        """NEW cards ordered by (created_at, card_id)."""
        ...

    def count_due_cards(
        self,
        user_id: UserId,
        *,
        now_utc: datetime,
        states: Collection[State],
        preset_id: PresetId | None = None,
    ) -> int: ...

    def count_due_between(
        self,
        user_id: UserId,
        *,
        start_utc: datetime,
        end_utc: datetime,
        states: Collection[State],
        preset_id: PresetId | None = None,
    ) -> int:
        """Cards due in [start, end), used by workload forecasts."""
        ...

    def count_new_cards(self, user_id: UserId, *, preset_id: PresetId | None = None) -> int: ...

    def delete(self, user_id: UserId, card_id: CardId, *, expected_version: int) -> None: ...


class ReviewLogRepository(Protocol):
    def add(self, user_id: UserId, log: ReviewLog) -> None: ...

    def get(self, user_id: UserId, log_id: ReviewLogId) -> ReviewLog | None: ...

    def list_for_card(
        self,
        user_id: UserId,
        card_id: CardId,
        *,
        ascending: bool = True,
        limit: int | None = None,
        after: tuple[datetime, ReviewLogId] | None = None,
    ) -> Sequence[ReviewLog]: ...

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
    ) -> Sequence[ReviewLog]: ...

    def count_new_introduced(
        self,
        user_id: UserId,
        *,
        preset_id: PresetId,
        study_day: StudyDay,
    ) -> int:
        """Count NEW introductions whose stored study_day matches."""
        ...

    def count_reviews(
        self,
        user_id: UserId,
        *,
        preset_id: PresetId,
        study_day: StudyDay,
    ) -> int:
        """Count REVIEW-state reviews whose stored study_day matches."""
        ...

    def claim_daily_slot(
        self,
        user_id: UserId,
        *,
        preset_id: PresetId,
        kind: DailySlotKind,
        study_day: StudyDay,
        limit: int,
    ) -> bool:
        """Atomically reserve a slot for a stored study_day; rollback releases it."""
        ...

    def retention_counts(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
        include_learning: bool = False,
    ) -> RatingCounts: ...

    def count_by_day(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
    ) -> Mapping[StudyDay, int]: ...

    def duration_ms_by_day(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
    ) -> Mapping[StudyDay, int]: ...

    def interval_histogram(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
        edges_days: Sequence[int],
    ) -> Mapping[tuple[int, int], int]: ...

    def lapse_counts(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay,
        to_day: StudyDay,
    ) -> LapseCounts: ...


class PresetRepository(Protocol):
    def get(self, user_id: UserId, preset_id: PresetId) -> SchedulingPreset | None: ...

    def list_for_user(self, user_id: UserId) -> Sequence[SchedulingPreset]: ...

    def add(self, user_id: UserId, preset: SchedulingPreset) -> None: ...

    def save(
        self,
        user_id: UserId,
        preset: SchedulingPreset,
        *,
        expected_version: int,
    ) -> SchedulingPreset: ...

    def delete(self, user_id: UserId, preset_id: PresetId, *, expected_version: int) -> None:
        """Delete a preset; must fail if any card still references it."""
        ...


class UserSettingsRepository(Protocol):
    def get(self, user_id: UserId) -> UserSettings | None: ...

    def save(self, settings: UserSettings, *, expected_version: int) -> UserSettings: ...
