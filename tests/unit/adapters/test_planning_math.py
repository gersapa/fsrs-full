from __future__ import annotations

import pytest

from fsrs_core.adapters.fsrs import PyFsrsEngine
from fsrs_core.kernel.errors import ValidationError


def test_planning_math_representative_values() -> None:
    engine = PyFsrsEngine()
    assert engine.next_interval(10.0, 0.9, -0.2, 36500) == 10
    assert engine.next_interval(10.0, 0.8, -0.2, 36500) == 30
    assert engine.next_interval(0.001, 0.9, -0.2, 36500) == 1
    assert engine.next_interval(1e6, 0.9, -0.2, 365) == 365

    assert engine.retrievability_at(10.0, 0, -0.1542) == 1.0
    assert engine.retrievability_at(10.0, 10, -0.1542) == pytest.approx(0.9, abs=0.01)

    assert engine.retrievability_at_seconds(10.0, 0, -0.1542) == 1.0
    assert engine.retrievability_at_seconds(
        10.0, 10 * 86_400, -0.1542
    ) == engine.retrievability_at(10.0, 10, -0.1542)
    assert engine.retrievability_at_seconds(
        10.0, 5 * 86_400, -0.1542
    ) == pytest.approx(engine.retrievability_at(10.0, 5, -0.1542), abs=1e-9)

    assert engine.fuzz_bounds(3, 0, 36500) == (2, 4)
    assert engine.fuzz_bounds(10, 9, 36500) == (10, 12)
    assert engine.fuzz_bounds(10, 10, 36500) == (8, 12)
    assert engine.fuzz_bounds(100, 10, 5) == (2, 5)


def test_planning_math_return_types() -> None:
    engine = PyFsrsEngine()
    interval = engine.next_interval(10.0, 0.9, -0.2, 36500)
    retrievability = engine.retrievability_at(10.0, 10, -0.1542)
    retrievability_seconds = engine.retrievability_at_seconds(10.0, 86_400, -0.1542)
    bounds = engine.fuzz_bounds(10, 9, 36500)

    assert isinstance(interval, int)
    assert isinstance(retrievability, float)
    assert isinstance(retrievability_seconds, float)
    assert isinstance(bounds, tuple)
    assert all(isinstance(value, int) for value in bounds)


@pytest.mark.parametrize(
    ("call",),
    [
        (lambda engine: engine.next_interval(0.0, 0.9, -0.2, 36500),),
        (lambda engine: engine.next_interval(10.0, 1.0, -0.2, 36500),),
        (lambda engine: engine.next_interval(10.0, 0.9, 0.0, 36500),),
        (lambda engine: engine.next_interval(10.0, 0.9, 0.2, 36500),),
        (lambda engine: engine.next_interval(10.0, 0.9, -0.2, 0),),
        (lambda engine: engine.retrievability_at(0.0, 10, -0.1542),),
        (lambda engine: engine.retrievability_at(10.0, -1, -0.1542),),
        (lambda engine: engine.retrievability_at(10.0, 10, 0.0),),
        (lambda engine: engine.retrievability_at_seconds(0.0, 86_400, -0.1542),),
        (lambda engine: engine.retrievability_at_seconds(10.0, -1, -0.1542),),
        (lambda engine: engine.retrievability_at_seconds(10.0, 2**32, -0.1542),),
        (lambda engine: engine.retrievability_at_seconds(10.0, 86_400, 0.0),),
        (lambda engine: engine.fuzz_bounds(-1, 0, 36500),),
        (lambda engine: engine.fuzz_bounds(10, -1, 36500),),
        (lambda engine: engine.fuzz_bounds(10, 9, 0),),
    ],
)
def test_planning_math_rejects_invalid_scalars(call) -> None:
    with pytest.raises(ValidationError):
        call(PyFsrsEngine())
