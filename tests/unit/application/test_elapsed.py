from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fsrs_core.application.elapsed import elapsed_days
from fsrs_core.domain import Card
from fsrs_core.kernel.study_calendar import StudyCalendar
from tests.helpers import make_learning_card, make_review_card


def test_new_card_has_no_elapsed_time(seeded, user, now) -> None:
    preset, settings = seeded
    card = Card.new(user, preset.id, now)

    assert elapsed_days(card, now, settings.calendar) == (0, 0)


def test_review_card_uses_study_days(seeded, user, now) -> None:
    preset, settings = seeded
    card = make_review_card(user, preset, now, last_review_days=7)

    assert elapsed_days(card, now, settings.calendar) == (7, 7)


def test_learning_step_under_24_hours_is_same_day_across_boundary(seeded, user) -> None:
    preset, _settings = seeded
    # 01:00 UTC is 03:00 in Berlin (study day Oct 29); 05:00 UTC is 07:00
    # (study day Oct 30). Four real hours later, the study day changed but the
    # engine still sees a same-day step.
    at = datetime(2026, 10, 30, 5, 0, tzinfo=UTC)
    card = make_learning_card(user, preset, at, last_review_minutes=240)
    calendar = StudyCalendar.from_timezone("Europe/Berlin", day_start_hour=4)

    study_days, engine_days = elapsed_days(card, at, calendar)

    assert study_days == 1
    assert engine_days == 0


def test_learning_step_at_least_24_hours_uses_study_days(seeded, user, now) -> None:
    preset, settings = seeded
    card = make_learning_card(user, preset, now, last_review_minutes=60)
    assert card.last_review is not None
    at = card.last_review + timedelta(days=2)

    study_days, engine_days = elapsed_days(card, at, settings.calendar)

    assert engine_days == study_days
    assert study_days == 2
