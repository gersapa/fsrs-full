from __future__ import annotations

import struct

import pytest

from fsrs_core import _native
from fsrs_core.adapters.fsrs import PyFsrsEngine
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS

from .reference_planning import (
    get_fuzz_range,
    next_interval_capped,
    power_forgetting_curve,
)

STABILITIES = (0.001, 0.01, 0.1, 0.5, 1.0, 2.0, 2.5, 5.0, 10.0, 50.0, 100.0, 1000.0, 10000.0, 1e6)
RETENTIONS = (0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 0.99)
DECAYS = (-0.1, -0.1542, -0.2, -0.5, -0.8)
MAXIMUMS = (1, 2, 3, 10, 30, 365, 36500)
ELAPSED = (0, 1, 2, 7, 10, 30, 365, 4000)
SECONDS = (0, 1, 60, 3600, 43_200, 86_399, 86_400, 86_401, 604_800, 31_548_123, 2**32 - 1)


def bits(value: float) -> bytes:
    return struct.pack("<d", value)


def test_next_interval_matches_fsrs_helper() -> None:
    for stability in STABILITIES:
        for retention in RETENTIONS:
            for decay in DECAYS:
                for maximum in MAXIMUMS:
                    actual = _native.next_interval(
                        stability, retention, decay, maximum
                    )
                    expected = next_interval_capped(
                        stability, retention, decay, maximum
                    )
                    assert actual == expected, (
                        stability,
                        retention,
                        decay,
                        maximum,
                        actual,
                        expected,
                    )


def test_retrievability_at_matches_fsrs_helper_bit_for_bit() -> None:
    for stability in STABILITIES:
        for decay in DECAYS:
            for elapsed in ELAPSED:
                actual = _native.retrievability_at(stability, elapsed, decay)
                expected = power_forgetting_curve(elapsed, stability, decay)
                assert bits(actual) == bits(expected), (
                    stability,
                    decay,
                    elapsed,
                    actual,
                    expected,
                )


def test_retrievability_seconds_at_whole_days_matches_day_api_bit_for_bit() -> None:
    weights = list(DEFAULT_FSRS6_PARAMETERS)
    for stability in STABILITIES:
        for days in ELAPSED:
            actual = _native.retrievability_seconds(
                weights, 0.9, stability, days * 86_400
            )
            expected = _native.retrievability(weights, 0.9, stability, days)
            assert bits(actual) == bits(expected), (
                stability,
                days,
                actual,
                expected,
            )


def test_retrievability_at_seconds_matches_fsrs_helper_bit_for_bit() -> None:
    for stability in STABILITIES:
        for decay in DECAYS:
            for seconds in SECONDS:
                actual = _native.retrievability_at_seconds(stability, seconds, decay)
                expected = power_forgetting_curve(
                    seconds / 86_400.0, stability, decay
                )
                assert bits(actual) == bits(expected), (
                    stability,
                    decay,
                    seconds,
                    actual,
                    expected,
                )


def test_engine_retrievability_at_seconds_matches_native_bit_for_bit() -> None:
    engine = PyFsrsEngine()
    for stability in STABILITIES:
        for decay in DECAYS:
            for seconds in SECONDS:
                actual = engine.retrievability_at_seconds(stability, seconds, decay)
                expected = _native.retrievability_at_seconds(stability, seconds, decay)
                assert bits(actual) == bits(expected), (stability, decay, seconds)


def test_native_scheduler_retrievability_seconds_matches_module_function() -> None:
    weights = list(DEFAULT_FSRS6_PARAMETERS)
    scheduler = _native.NativeScheduler(weights, 0.9, [], [], 36_500, False)
    for seconds in SECONDS:
        assert bits(scheduler.retrievability_seconds(10.0, seconds)) == bits(
            _native.retrievability_seconds(weights, 0.9, 10.0, seconds)
        )


def test_retrievability_seconds_rejects_negative_and_too_large() -> None:
    weights = list(DEFAULT_FSRS6_PARAMETERS)
    for seconds in (-1, 2**32):
        with pytest.raises(ValueError):
            _native.retrievability_seconds(weights, 0.9, 10.0, seconds)
        with pytest.raises(ValueError):
            _native.retrievability_at_seconds(10.0, seconds, -0.2)


@pytest.mark.parametrize(
    ("stability", "decay"),
    [
        (0.0, -0.2),
        (-1.0, -0.2),
        (float("inf"), -0.2),
        (10.0, 0.0),
        (10.0, 0.2),
    ],
)
def test_retrievability_at_seconds_rejects_invalid_scalars(
    stability: float, decay: float
) -> None:
    with pytest.raises(ValueError):
        _native.retrievability_at_seconds(stability, 86_400, decay)


def test_fuzz_bounds_matches_fsrs_helper() -> None:
    for maximum in (1, 2, 10, 365, 36500):
        for interval in range(0, 501):
            lasts = {0, 1, 2, 3, 5, 10, 50, 100}
            for delta in (-1, 0, 1):
                candidate = interval + delta
                if candidate >= 0:
                    lasts.add(candidate)
            for last in lasts:
                actual = _native.fuzz_bounds(interval, last, maximum)
                expected = get_fuzz_range(interval, last, maximum)
                assert actual == expected, (interval, last, maximum, actual, expected)


def test_fuzz_bounds_is_not_fuzz_range() -> None:
    # FSRS Helper has no short-interval early exit and its low bound can differ.
    assert _native.fuzz_range(2, 365) == (2, 2)
    assert _native.fuzz_bounds(2, 0, 365) == (2, 3)
    assert _native.fuzz_bounds(10, 9, 365) == (10, 12)
    assert _native.fuzz_bounds(10, 10, 365) == (8, 12)
