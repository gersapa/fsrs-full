from __future__ import annotations

from datetime import timedelta

import pytest

from fsrs_core.domain.simulation import (
    DEFAULT_FIRST_RATING_PROB,
    ForecastRequest,
    RetentionConstraint,
    RetentionWorkloadPoint,
    SimulationLimits,
    SimulationProfile,
    WhatIfScenario,
)
from fsrs_core.kernel.errors import ValidationError


def test_defaults_are_valid() -> None:
    profile = SimulationProfile()
    assert profile.first_rating_prob == DEFAULT_FIRST_RATING_PROB
    assert SimulationLimits(deck_size=100).learn_span_days == 365
    assert ForecastRequest().ratings == "good"
    assert ForecastRequest(ratings="profile").profile is not None


@pytest.mark.parametrize(
    "field, value",
    [
        ("first_rating_prob", (1.0, 0.0, 0.0)),
        ("review_rating_prob", (1.0, 0.0, 0.0, 0.0)),
        ("learning_step_count", 6),
    ],
)
def test_profile_rejects_bad_shapes(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        SimulationProfile(**{field: value})


def test_profile_rejects_zero_sum_rows() -> None:
    with pytest.raises(ValidationError):
        SimulationProfile(first_rating_prob=(0.0, 0.0, 0.0, 0.0))


def test_limits_validate_ranges() -> None:
    with pytest.raises(ValidationError):
        SimulationLimits(deck_size=0)
    with pytest.raises(ValidationError):
        SimulationLimits(deck_size=10, learn_span_days=0)
    with pytest.raises(ValidationError):
        SimulationLimits(deck_size=10, suspend_after_lapses=0)


def test_forecast_request_rejects_unknown_modes() -> None:
    with pytest.raises(ValidationError):
        ForecastRequest(method="magic")
    with pytest.raises(ValidationError):
        ForecastRequest(ratings="magic")
    with pytest.raises(ValidationError):
        ForecastRequest(horizon_days=0)
    with pytest.raises(ValidationError):
        ForecastRequest(review_hour_local=24)


def test_scenario_validates_overrides() -> None:
    with pytest.raises(ValidationError):
        WhatIfScenario(desired_retention=1.0)
    with pytest.raises(ValidationError):
        WhatIfScenario(new_per_day=-1)
    with pytest.raises(ValidationError):
        WhatIfScenario(learning_steps=(timedelta(0),))


def test_retention_point_validates_ranges() -> None:
    with pytest.raises(ValidationError):
        RetentionWorkloadPoint(
            retention=1.1,
            mean_reviews_per_day=1.0,
            peak_reviews_per_day=1,
            total_reviews=1,
            total_seconds=1.0,
        )
    with pytest.raises(ValidationError):
        RetentionConstraint(max_reviews_per_day=-1)
