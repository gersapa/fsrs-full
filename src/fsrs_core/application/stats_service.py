"""Retention, workload, interval, and lapse statistics."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime

from fsrs_core.domain.dto import (
    DailyWorkload,
    ForecastDay,
    IntervalDistribution,
    LapseCounts,
    RetentionStats,
    StatsSummary,
    WorkloadStats,
)
from fsrs_core.kernel.clock import Clock
from fsrs_core.kernel.enums import State
from fsrs_core.kernel.errors import SettingsNotFound, ValidationError
from fsrs_core.kernel.ids import PresetId, UserId
from fsrs_core.kernel.study_calendar import StudyCalendar
from fsrs_core.kernel.study_day import StudyDay
from fsrs_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

DEFAULT_INTERVAL_EDGES: tuple[int, ...] = (
    1,
    2,
    3,
    5,
    7,
    10,
    14,
    21,
    30,
    60,
    90,
    180,
    365,
)


class StatsService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    def _range(
        self,
        uow: UnitOfWork,
        user_id: UserId,
        from_day: StudyDay | None,
        to_day: StudyDay | None,
    ) -> tuple[StudyCalendar, StudyDay, StudyDay]:
        settings = uow.settings.get(user_id)
        if settings is None:
            raise SettingsNotFound(user_id)
        calendar = settings.calendar
        end = to_day or calendar.study_day(self._clock.now_utc())
        start = from_day or end.add_days(-29)
        if start > end:
            raise ValidationError("from_day must not be after to_day")
        return calendar, start, end

    def retention(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay | None = None,
        to_day: StudyDay | None = None,
        include_learning: bool = False,
    ) -> RetentionStats:
        with self._uow_factory() as uow:
            _calendar, start, end = self._range(uow, user_id, from_day, to_day)
            counts = uow.review_logs.retention_counts(
                user_id,
                preset_ids=preset_ids,
                from_day=start,
                to_day=end,
                include_learning=include_learning,
            )
            return RetentionStats(
                from_day=start,
                to_day=end,
                include_learning=include_learning,
                counts=counts,
            )

    def workload(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay | None = None,
        to_day: StudyDay | None = None,
        forecast_days: int = 30,
    ) -> WorkloadStats:
        if forecast_days < 0:
            raise ValidationError("forecast_days must be non-negative")
        with self._uow_factory() as uow:
            calendar, start, end = self._range(uow, user_id, from_day, to_day)
            review_counts = dict(
                uow.review_logs.count_by_day(
                    user_id,
                    preset_ids=preset_ids,
                    from_day=start,
                    to_day=end,
                )
            )
            durations = dict(
                uow.review_logs.duration_ms_by_day(
                    user_id,
                    preset_ids=preset_ids,
                    from_day=start,
                    to_day=end,
                )
            )
            days = tuple(
                DailyWorkload(
                    study_day=day,
                    reviews=review_counts.get(day, 0),
                    duration_ms=durations.get(day, 0),
                )
                for day in sorted(set(review_counts) | set(durations))
            )

            forecast: list[ForecastDay] = []
            for offset in range(forecast_days):
                day = end.add_days(offset)
                day_start, day_end = calendar.day_bounds(day)
                due = self._count_due_between(
                    uow,
                    user_id,
                    day_start,
                    day_end,
                    preset_ids,
                )
                forecast.append(ForecastDay(study_day=day, due_count=due))
            return WorkloadStats(days=days, forecast=tuple(forecast))

    @staticmethod
    def _count_due_between(
        uow: UnitOfWork,
        user_id: UserId,
        start: datetime,
        end: datetime,
        preset_ids: Collection[PresetId] | None,
    ) -> int:
        states = (State.LEARNING, State.REVIEW, State.RELEARNING)
        if preset_ids is None:
            return uow.cards.count_due_between(
                user_id,
                start_utc=start,
                end_utc=end,
                states=states,
            )
        return sum(
            uow.cards.count_due_between(
                user_id,
                start_utc=start,
                end_utc=end,
                states=states,
                preset_id=preset_id,
            )
            for preset_id in set(preset_ids)
        )

    def interval_distribution(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay | None = None,
        to_day: StudyDay | None = None,
        edges_days: Collection[int] | None = None,
    ) -> IntervalDistribution:
        edges = tuple(edges_days or DEFAULT_INTERVAL_EDGES)
        with self._uow_factory() as uow:
            _calendar, start, end = self._range(uow, user_id, from_day, to_day)
            bins = dict(
                uow.review_logs.interval_histogram(
                    user_id,
                    preset_ids=preset_ids,
                    from_day=start,
                    to_day=end,
                    edges_days=edges,
                )
            )
            return IntervalDistribution(bins=bins, total=sum(bins.values()))

    def lapses(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay | None = None,
        to_day: StudyDay | None = None,
    ) -> LapseCounts:
        with self._uow_factory() as uow:
            _calendar, start, end = self._range(uow, user_id, from_day, to_day)
            return uow.review_logs.lapse_counts(
                user_id,
                preset_ids=preset_ids,
                from_day=start,
                to_day=end,
            )

    def summary(
        self,
        user_id: UserId,
        *,
        preset_ids: Collection[PresetId] | None = None,
        from_day: StudyDay | None = None,
        to_day: StudyDay | None = None,
    ) -> StatsSummary:
        return StatsSummary(
            retention=self.retention(
                user_id,
                preset_ids=preset_ids,
                from_day=from_day,
                to_day=to_day,
            ),
            workload=self.workload(
                user_id,
                preset_ids=preset_ids,
                from_day=from_day,
                to_day=to_day,
            ),
            interval_distribution=self.interval_distribution(
                user_id,
                preset_ids=preset_ids,
                from_day=from_day,
                to_day=to_day,
            ),
            lapses=self.lapses(
                user_id,
                preset_ids=preset_ids,
                from_day=from_day,
                to_day=to_day,
            ),
        )
