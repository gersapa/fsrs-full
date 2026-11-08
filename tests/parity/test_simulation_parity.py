"""Differential tests for the aggregate simulator.

`fsrs-rs-python 0.9.3` bundles the same `fsrs 6.6.2`, so the two paths must be
bit-identical for the same config and seed. The binding does not expose
`existing_cards`, `expected_workload` or `extract_simulator_config`; those are
covered by Rust unit tests and invariants instead.
"""

from __future__ import annotations

import struct

import pytest

from fsrs_core import _native
from fsrs_core.adapters.fsrs.simulation import RustSimulationEngine
from fsrs_core.domain.simulation import (
    SimulationLimits,
    SimulationProfile,
    SimulationRequest,
)
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS

pytestmark = pytest.mark.skipif(
    not hasattr(_native, "simulate"),
    reason="native extension is stale; rebuild with `uv run maturin develop`",
)


def _config(limits: SimulationLimits, profile: SimulationProfile):
    fsrs_rs_python = pytest.importorskip("fsrs_rs_python")
    return fsrs_rs_python.SimulatorConfig(
        deck_size=limits.deck_size,
        learn_span=limits.learn_span_days,
        max_cost_perday=limits.max_cost_per_day_seconds,
        max_ivl=limits.maximum_interval_days,
        first_rating_prob=list(profile.first_rating_prob),
        review_rating_prob=list(profile.review_rating_prob),
        learn_limit=limits.learn_limit_per_day
        if limits.learn_limit_per_day is not None
        else 2**64 - 1,
        review_limit=limits.review_limit_per_day
        if limits.review_limit_per_day is not None
        else 2**64 - 1,
        new_cards_ignore_review_limit=limits.new_cards_ignore_review_limit,
        learning_step_transitions=[
            list(row) for row in profile.learning_step_transitions
        ],
        relearning_step_transitions=[
            list(row) for row in profile.relearning_step_transitions
        ],
        state_rating_costs=[list(row) for row in profile.state_rating_costs],
        learning_step_count=profile.learning_step_count,
        relearning_step_count=profile.relearning_step_count,
        suspend_after_lapses=limits.suspend_after_lapses,
    )


def _request(seed: int | None = 42) -> SimulationRequest:
    return SimulationRequest(
        parameters=DEFAULT_FSRS6_PARAMETERS,
        desired_retention=0.9,
        profile=SimulationProfile(),
        limits=SimulationLimits(
            deck_size=50,
            learn_span_days=30,
            learn_limit_per_day=5,
            review_limit_per_day=50,
        ),
        seed=seed,
    )


def _f32(value: float) -> bytes:
    return struct.pack("<f", value)


def test_simulate_matches_fsrs_rs_python() -> None:
    fsrs_rs_python = pytest.importorskip("fsrs_rs_python")
    request = _request()
    config = _config(request.limits, request.profile)

    expected = fsrs_rs_python.simulate(
        list(request.parameters), request.desired_retention, config, request.seed
    )
    actual = RustSimulationEngine().simulate(request)

    assert len(actual.days) == len(expected.memorized_cnt_per_day)
    for index, day in enumerate(actual.days):
        assert _f32(day.memorized) == _f32(expected.memorized_cnt_per_day[index])
        assert day.reviews == expected.review_cnt_per_day[index]
        assert day.learn == expected.learn_cnt_per_day[index]
        assert _f32(day.seconds) == _f32(expected.cost_per_day[index])
        assert day.correct == expected.correct_cnt_per_day[index]
        assert day.introduced_total == expected.introduced_cnt_per_day[index]

    if expected.average_desired_retention is None:
        assert actual.average_desired_retention is None
    else:
        assert actual.average_desired_retention is not None
        assert _f32(actual.average_desired_retention) == _f32(
            expected.average_desired_retention
        )


def test_seed_none_matches_seed_42() -> None:
    engine = RustSimulationEngine()

    default = engine.simulate(_request(seed=None))
    explicit = engine.simulate(_request(seed=42))

    assert default == explicit


@pytest.mark.slow
def test_optimal_retention_matches_fsrs_rs_python() -> None:
    fsrs_rs_python = pytest.importorskip("fsrs_rs_python")
    request = _request()
    config = _config(request.limits, request.profile)

    expected = fsrs_rs_python.optimal_retention(
        config, list(request.parameters), None
    )
    actual = RustSimulationEngine().optimal_retention(request)

    assert _f32(actual) == _f32(expected)
