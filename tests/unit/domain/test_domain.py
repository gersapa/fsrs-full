from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from fsrs_core.application.effective_config import EffectiveConfigResolver
from fsrs_core.domain import (
    Card,
    DailyLimits,
    ReviewLog,
    SchedulerConfig,
    SchedulingPreset,
    UserSettings,
)
from fsrs_core.domain.overrides import RetentionSource
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import (
    InvalidRetention,
    InvalidSchedulerConfig,
    InvalidTimezone,
    ValidationError,
)
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_day import StudyDay

NOW = datetime(2026, 10, 30, 9, 0, tzinfo=UTC)


def make_preset(user: UserId, retention: float = 0.9) -> SchedulingPreset:
    preset = SchedulingPreset.default(user, now=NOW)
    if retention != 0.9:
        return preset.with_scheduler(preset.scheduler.with_retention(retention), now=NOW)
    return preset


def make_new_card(user: UserId, preset: SchedulingPreset) -> Card:
    return Card.new(user, preset.id, NOW)


def make_log(
    user: UserId,
    preset: SchedulingPreset,
    card: Card,
    **overrides: object,
) -> ReviewLog:
    values: dict[str, object] = {
        "id": ReviewLogId(uuid4()),
        "user_id": user,
        "card_id": card.id,
        "preset_id": preset.id,
        "preset_version": preset.version,
        "sequence": 0,
        "parameters_hash": "abc123",
        "rating": Rating.GOOD,
        "review_time": NOW,
        "study_day": StudyDay(NOW.date()),
        "timezone": "UTC",
        "day_start_hour": 4,
        "utc_offset_minutes": 0,
        "elapsed_study_days": 0,
        "elapsed_engine_days": 0,
        "effective_desired_retention": 0.9,
        "retention_source": RetentionSource.PRESET,
        "state_before": State.NEW,
        "step_before": 0,
        "stability_before": None,
        "difficulty_before": None,
        "state_after": State.LEARNING,
        "step_after": 1,
        "stability_after": 2.3,
        "difficulty_after": 5.0,
        "scheduled_interval_days": 0,
        "scheduled_interval_seconds": 600,
        "duration_ms": None,
        "created_at": NOW,
    }
    values.update(overrides)
    return ReviewLog(**values)  # type: ignore[arg-type]


def test_scheduler_config_defaults() -> None:
    config = SchedulerConfig()
    assert len(config.parameters) == 21
    assert config.desired_retention == 0.9
    assert config.learning_steps == (timedelta(minutes=1), timedelta(minutes=10))
    assert config.relearning_steps == (timedelta(minutes=10),)
    assert config.maximum_interval == 36500
    assert config.enable_fuzzing is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"parameters": (0.1,) * 20},
        {"parameters": (float("nan"),) + (0.1,) * 20},
        {"desired_retention": 0.0},
        {"desired_retention": 1.0},
        {"learning_steps": (timedelta(0),)},
        {"maximum_interval": 0},
    ],
)
def test_scheduler_config_validation(kwargs: dict[str, object]) -> None:
    with pytest.raises(InvalidSchedulerConfig):
        SchedulerConfig(**kwargs)  # type: ignore[arg-type]


def test_parameters_hash_ignores_retention() -> None:
    config = SchedulerConfig()
    assert config.parameters_hash == config.with_retention(0.95).parameters_hash
    changed = SchedulerConfig(parameters=(config.parameters[0] + 1, *config.parameters[1:]))
    assert changed.parameters_hash != config.parameters_hash


def test_with_retention_reuses_the_config_when_unchanged() -> None:
    config = SchedulerConfig()
    assert config.with_retention(config.desired_retention) is config

    changed = config.with_retention(0.95)
    assert changed is not config
    assert changed.desired_retention == 0.95
    assert changed.parameters == config.parameters


def test_daily_limits_validation() -> None:
    assert DailyLimits().new_per_day == 20
    with pytest.raises(ValidationError):
        DailyLimits(new_per_day=-1)
    with pytest.raises(ValidationError):
        DailyLimits(reviews_per_day=-1)


def test_new_card_defaults() -> None:
    user = UserId(uuid4())
    preset = make_preset(user)
    card = make_new_card(user, preset)
    assert card.state is State.NEW
    assert card.step == 0
    assert card.stability is None
    assert card.last_review is None
    assert card.due == NOW
    assert card.is_new


def test_card_state_invariants() -> None:
    user = UserId(uuid4())
    preset = make_preset(user)
    card = make_new_card(user, preset)

    with pytest.raises(ValidationError):
        Card(
            id=card.id,
            user_id=user,
            preset_id=preset.id,
            state=State.NEW,
            step=0,
            stability=1.0,
            difficulty=5.0,
            due=NOW,
            last_review=None,
            created_at=NOW,
            updated_at=NOW,
        )

    with pytest.raises(ValidationError):
        Card(
            id=card.id,
            user_id=user,
            preset_id=preset.id,
            state=State.REVIEW,
            step=1,
            stability=10.0,
            difficulty=5.0,
            due=NOW,
            last_review=NOW,
            created_at=NOW,
            updated_at=NOW,
            reps=1,
        )

    with pytest.raises(ValidationError):
        Card(
            id=card.id,
            user_id=user,
            preset_id=preset.id,
            state=State.LEARNING,
            step=None,
            stability=10.0,
            difficulty=5.0,
            due=NOW,
            last_review=NOW,
            created_at=NOW,
            updated_at=NOW,
            reps=1,
        )

    with pytest.raises(InvalidRetention):
        Card(
            id=card.id,
            user_id=user,
            preset_id=preset.id,
            state=State.NEW,
            step=0,
            stability=None,
            difficulty=None,
            due=NOW,
            last_review=None,
            created_at=NOW,
            updated_at=NOW,
            retention_override=1.0,
        )


def test_review_log_validation() -> None:
    user = UserId(uuid4())
    preset = make_preset(user)
    card = make_new_card(user, preset)
    make_log(user, preset, card)

    with pytest.raises(ValidationError):
        make_log(user, preset, card, state_after=State.NEW)
    with pytest.raises(ValidationError):
        make_log(user, preset, card, step_before=1)
    with pytest.raises(ValidationError):
        make_log(user, preset, card, elapsed_study_days=-1)
    with pytest.raises(InvalidRetention):
        make_log(user, preset, card, effective_desired_retention=1.1)
    with pytest.raises(ValidationError):
        make_log(user, preset, card, day_start_hour=24)
    with pytest.raises(ValidationError):
        make_log(
            user,
            preset,
            card,
            state_before=State.REVIEW,
            step_before=None,
            stability_before=None,
            difficulty_before=None,
            state_after=State.REVIEW,
            step_after=None,
        )
    with pytest.raises(ValidationError):
        make_log(user, preset, card, state_after=State.REVIEW, step_after=1)


def test_preset_default_and_modifiers() -> None:
    user = UserId(uuid4())
    preset = SchedulingPreset.default(user, now=NOW)
    assert preset.name == "Default"
    assert preset.version == 0
    assert preset.scheduler.desired_retention == 0.9

    updated = preset.with_scheduler(preset.scheduler.with_retention(0.95), now=NOW)
    assert updated.version == 0
    assert updated.scheduler.desired_retention == 0.95
    assert updated.created_at == preset.created_at

    limited = updated.with_limits(DailyLimits(new_per_day=5), now=NOW)
    assert limited.version == 0

    with pytest.raises(ValidationError):
        SchedulingPreset.default(user, name="", now=NOW)


def test_settings_validation() -> None:
    user = UserId(uuid4())
    settings = UserSettings(user_id=user, timezone="Europe/Berlin")
    assert settings.calendar.tz.key == "Europe/Berlin"

    with pytest.raises(InvalidTimezone):
        UserSettings(user_id=user, timezone="Not/AZone")
    with pytest.raises(ValidationError):
        UserSettings(user_id=user, timezone="UTC", day_start_hour=24)


def test_effective_config_precedence() -> None:
    user = UserId(uuid4())
    preset = make_preset(user, 0.9)
    resolver = EffectiveConfigResolver()

    plain = make_new_card(user, preset)
    preset_config = resolver.resolve(preset, plain)
    assert preset_config.desired_retention == 0.9
    assert preset_config.retention_source is RetentionSource.PRESET

    deck = resolver.resolve(preset, plain, deck_retention_override=0.85)
    assert deck.desired_retention == 0.85
    assert deck.retention_source is RetentionSource.DECK

    card_override = Card(
        id=CardId(uuid4()),
        user_id=user,
        preset_id=preset.id,
        state=State.NEW,
        step=0,
        stability=None,
        difficulty=None,
        due=NOW,
        last_review=None,
        created_at=NOW,
        updated_at=NOW,
        retention_override=0.95,
    )
    card_config = resolver.resolve(preset, card_override, deck_retention_override=0.85)
    assert card_config.desired_retention == 0.95
    assert card_config.retention_source is RetentionSource.CARD
    assert card_config.scheduler.parameters_hash == preset.scheduler.parameters_hash

    with pytest.raises(InvalidRetention):
        resolver.resolve(preset, plain, deck_retention_override=1.0)


def test_preset_id_and_card_id_are_distinct_types() -> None:
    # Smoke test that the NewType IDs are usable at runtime.
    assert isinstance(PresetId(uuid4()), type(uuid4()))
