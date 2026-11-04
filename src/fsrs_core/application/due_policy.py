"""Turn an engine outcome into a real due instant."""

from __future__ import annotations

from datetime import datetime, timedelta

from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.kernel.enums import State
from fsrs_core.kernel.study_calendar import StudyCalendar, as_utc


def apply_due_policy(
    outcome: ReviewOutcome,
    calendar: StudyCalendar,
    review_at: datetime,
) -> datetime:
    """Normalise a REVIEW due date into the target study day.

    py-fsrs adds whole 24-hour days, which can land before the target study day
    starts on a 25-hour fall-back day. Learning/relearning steps keep their exact
    minute-level due and may cross the boundary.
    """
    at = as_utc(review_at)
    if outcome.state_after is not State.REVIEW:
        return as_utc(outcome.due_raw)

    target_day = calendar.study_day(at).add_days(outcome.interval_days)
    earliest = calendar.day_start(target_day)
    latest = calendar.day_end(target_day) - timedelta(microseconds=1)
    raw_due = as_utc(outcome.due_raw)

    if latest < earliest:  # a skipped local date (e.g. Pacific/Apia 2011-12-30)
        return earliest
    if raw_due < earliest:
        return earliest
    if raw_due > latest:
        return latest
    return raw_due
