from __future__ import annotations

from fsrs_core.adapters.fsrs.engine import PyFsrsEngine
from fsrs_core.ports import PlanningMath
from fsrs_core.ports.planning import PlanningMath as PlanningMathModule


def test_planning_math_is_exported() -> None:
    assert PlanningMath is PlanningMathModule


def test_engine_exposes_the_planning_math_surface() -> None:
    assert callable(PlanningMath.next_interval)
    assert callable(PlanningMath.retrievability_at)
    assert callable(PlanningMath.retrievability_at_seconds)
    assert callable(PlanningMath.fuzz_bounds)

    engine = PyFsrsEngine()
    assert isinstance(engine, PlanningMath)
    assert callable(engine.next_interval)
    assert callable(engine.retrievability_at)
    assert callable(engine.retrievability_at_seconds)
    assert callable(engine.fuzz_bounds)
