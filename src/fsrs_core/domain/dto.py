"""Data-transfer objects shared by ports and application services."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.ids import CardId, PresetId
from fsrs_core.kernel.study_day import StudyDay

from .card import Card
from .overrides import RetentionSource
from .review_log import ReviewLog


@dataclass(frozen=True, slots=True)
class ReviewOutcome:
    """The engine's result for one rating, before persistence."""

    rating: Rating
    state_before: State
    step_before: int | None
    stability_before: float | None
    difficulty_before: float | None
    state_after: State
    step_after: int | None
    stability_after: float
    difficulty_after: float
    due_raw: datetime
    interval_days: int
    interval_seconds: int
    elapsed_study_days: int
    elapsed_engine_days: int


@dataclass(frozen=True, slots=True)
class ReviewPreview:
    card_id: CardId
    effective_desired_retention: float
    retention_source: RetentionSource
    retrievability: float
    outcomes: Mapping[Rating, ReviewOutcome]


@dataclass(frozen=True, slots=True)
class ReviewResult:
    card: Card
    log: ReviewLog


class QueueBucket(StrEnum):
    LEARNING = "learning"
    REVIEW = "review"
    NEW = "new"


@dataclass(frozen=True, slots=True)
class QueueItem:
    card: Card
    preset_id: PresetId
    bucket: QueueBucket
    due: datetime


@dataclass(frozen=True, slots=True)
class PresetQueueCounts:
    preset_id: PresetId
    study_day: StudyDay
    new_introduced: int
    reviews_done: int
    learning_due: int
    review_due: int
    new_pending: int
    new_remaining: int
    reviews_remaining: int


@dataclass(frozen=True, slots=True)
class QueueCounts:
    by_preset: Mapping[PresetId, PresetQueueCounts]

    @property
    def new_remaining(self) -> int:
        return sum(c.new_remaining for c in self.by_preset.values())

    @property
    def reviews_remaining(self) -> int:
        return sum(c.reviews_remaining for c in self.by_preset.values())


@dataclass(frozen=True, slots=True)
class QueueSnapshot:
    items: tuple[QueueItem, ...]
    counts: QueueCounts


@dataclass(frozen=True, slots=True)
class RatingCounts:
    again: int = 0
    hard: int = 0
    good: int = 0
    easy: int = 0

    @property
    def total(self) -> int:
        return self.again + self.hard + self.good + self.easy

    @property
    def again_rate(self) -> float | None:
        return None if self.total == 0 else self.again / self.total


@dataclass(frozen=True, slots=True)
class RetentionStats:
    from_day: StudyDay
    to_day: StudyDay
    include_learning: bool
    counts: RatingCounts

    @property
    def retention(self) -> float | None:
        rate = self.counts.again_rate
        return None if rate is None else 1.0 - rate


@dataclass(frozen=True, slots=True)
class DailyWorkload:
    study_day: StudyDay
    reviews: int
    duration_ms: int


@dataclass(frozen=True, slots=True)
class ForecastDay:
    study_day: StudyDay
    due_count: int


@dataclass(frozen=True, slots=True)
class WorkloadStats:
    days: tuple[DailyWorkload, ...]
    forecast: tuple[ForecastDay, ...]


@dataclass(frozen=True, slots=True)
class IntervalDistribution:
    bins: Mapping[tuple[int, int], int]
    total: int


@dataclass(frozen=True, slots=True)
class LapseCounts:
    reviews: int
    lapses: int

    @property
    def lapse_rate(self) -> float | None:
        return None if self.reviews == 0 else self.lapses / self.reviews


@dataclass(frozen=True, slots=True)
class StatsSummary:
    retention: RetentionStats
    workload: WorkloadStats
    interval_distribution: IntervalDistribution
    lapses: LapseCounts
