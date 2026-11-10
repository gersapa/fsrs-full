from __future__ import annotations

import struct

from fsrs_core import _native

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
