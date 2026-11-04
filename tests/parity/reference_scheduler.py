"""Run corpus cases through the reference py-fsrs engine.

The output is plain JSON-serialisable data: enums become ints, datetimes become
ISO-8601 strings, and floats are left untouched so ``json.dumps`` round-trips
the exact ``f64`` bit pattern (Python's float repr is shortest-round-trip).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from fsrs_core.adapters.fsrs.reference_engine import ReferencePyFsrsEngine
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.kernel.enums import Rating

from .corpus import SchedulerCase, build_card, review_times


def outcome_to_dict(outcome: ReviewOutcome) -> dict[str, object]:
    """Flatten a :class:`ReviewOutcome` into JSON-friendly primitives."""
    return {
        "rating": int(outcome.rating),
        "state_before": int(outcome.state_before),
        "step_before": outcome.step_before,
        "stability_before": outcome.stability_before,
        "difficulty_before": outcome.difficulty_before,
        "state_after": int(outcome.state_after),
        "step_after": outcome.step_after,
        "stability_after": outcome.stability_after,
        "difficulty_after": outcome.difficulty_after,
        "due_raw": outcome.due_raw.isoformat(),
        "interval_days": outcome.interval_days,
        "interval_seconds": outcome.interval_seconds,
        "elapsed_study_days": outcome.elapsed_study_days,
        "elapsed_engine_days": outcome.elapsed_engine_days,
    }


def run_case(
    case: SchedulerCase, engine: ReferencePyFsrsEngine | None = None
) -> dict[str, object]:
    """Replay one case through the reference engine and return its results."""
    if engine is None:
        engine = ReferencePyFsrsEngine()

    outcomes: list[dict[str, object]] = []
    retrievability: list[float] = []

    for step, at in zip(case.steps, review_times(case), strict=True):
        card = build_card(step, at, case.start_utc)
        retrievability.append(
            engine.retrievability(card, at, step.elapsed_engine_days, case.config)
        )
        outcome = engine.review(
            card,
            Rating(step.rating),
            at,
            step.elapsed_engine_days,
            step.elapsed_engine_days,
            case.config,
            fuzzing=False,
        )
        outcomes.append(outcome_to_dict(outcome))

    return {
        "case_id": case.case_id,
        "kind": case.kind,
        "retrievability": retrievability,
        "outcomes": outcomes,
    }


def run_cases(cases: Iterable[SchedulerCase]) -> Iterator[dict[str, object]]:
    """Replay many cases, reusing a single engine instance."""
    engine = ReferencePyFsrsEngine()
    for case in cases:
        yield run_case(case, engine)
