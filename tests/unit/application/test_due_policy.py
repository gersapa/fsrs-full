from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fsrs_core.application.due_policy import apply_due_policy
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.study_calendar import StudyCalendar
from fsrs_core.kernel.study_day import StudyDay

BERLIN = StudyCalendar.from_timezone("Europe/Berlin", 4)


def outcome(
    *,
    state_after: State,
    interval_days: int,
    due_raw: datetime,
) -> ReviewOutcome:
    return ReviewOutcome(
        rating=Rating.GOOD,
        state_before=State.REVIEW,
        step_before=None,
        stability_before=10.0,
        difficulty_before=5.0,
        state_after=state_after,
        step_after=None if state_after is State.REVIEW else 0,
        stability_after=10.0,
        difficulty_after=5.0,
        due_raw=due_raw,
        interval_days=interval_days,
        interval_seconds=interval_days * 86400,
        elapsed_study_days=10,
        elapsed_engine_days=10,
    )


def test_review_due_is_normalised_into_target_study_day() -> None:
    review_at = datetime(2026, 10, 24, 2, 30, tzinfo=UTC)
    # A raw 24h interval lands at 02:30 UTC on Oct 25, which is 03:30 local
    # (CET) and therefore still belongs to study day Oct 24. The policy must
    # push it to the start of Oct 25's study day.
    raw_due = review_at + timedelta(days=1)
    result = apply_due_policy(
        outcome(state_after=State.REVIEW, interval_days=1, due_raw=raw_due),
        BERLIN,
        review_at,
    )
    target = StudyDay(date(2026, 10, 25))
    assert result == BERLIN.day_start(target)
    assert BERLIN.study_day(result) == target


def test_review_due_clamps_into_target_day_after_spring_forward() -> None:
    review_at = datetime(2026, 3, 28, 2, 59, tzinfo=UTC)  # 03:59 CET, study day Mar 27
    raw_due = review_at + timedelta(days=1)  # 04:59 CEST, study day Mar 29
    result = apply_due_policy(
        outcome(state_after=State.REVIEW, interval_days=1, due_raw=raw_due),
        BERLIN,
        review_at,
    )
    target = StudyDay(date(2026, 3, 28))
    assert BERLIN.study_day(result) == target
    assert BERLIN.day_start(target) <= result <= BERLIN.day_end(target)
    # The fallback must not collapse a one-day interval into the start of the
    # target day (one minute after the review).
    assert result - review_at > timedelta(hours=20)


def test_review_due_preserves_time_of_day_when_already_in_target_day() -> None:
    review_at = datetime(2026, 10, 30, 9, 0, tzinfo=UTC)
    raw_due = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
    result = apply_due_policy(
        outcome(state_after=State.REVIEW, interval_days=7, due_raw=raw_due),
        BERLIN,
        review_at,
    )
    assert result == raw_due
    assert BERLIN.study_day(result) == StudyDay(date(2026, 11, 6))


def test_learning_due_is_not_normalised() -> None:
    review_at = datetime(2026, 10, 30, 3, 55, tzinfo=UTC)
    raw_due = datetime(2026, 10, 30, 4, 5, tzinfo=UTC)
    result = apply_due_policy(
        outcome(state_after=State.LEARNING, interval_days=0, due_raw=raw_due),
        BERLIN,
        review_at,
    )
    assert result == raw_due
