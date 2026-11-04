"""``fsrs-full selfcheck``: a scheduler parity smoke test with no dev dependency.

The expectations below were produced by ``py-fsrs 6.3.2`` -- the reference the
whole project is measured against -- and pasted in as literals (see
``docs/plans/progress/phase-5-cases.py``). Running ``selfcheck`` therefore
verifies the native engine against frozen reference values without importing
py-fsrs, which matters on a machine where only the wheel is installed.

The comparison is exact, not approximate: floats are compared by their IEEE-754
bit patterns, because a one-ulp drift means the port is wrong, not "close".
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
from uuid import UUID

from fsrs_core.cli._exit import EXIT_MISMATCH, EXIT_OK
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.ids import CardId, PresetId, UserId

if TYPE_CHECKING:  # pragma: no cover - typing only
    from fsrs_core.adapters.fsrs.engine import RustFsrsEngine

_AT: Final = datetime(2026, 1, 11, 9, 0, tzinfo=UTC)
_START: Final = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
_USER: Final = UserId(UUID(int=1))
_PRESET: Final = PresetId(UUID(int=2))
_CARD: Final = CardId(UUID(int=3))

_CONFIGS: Final = {
    "default": SchedulerConfig(enable_fuzzing=False),
    "retention": SchedulerConfig(
        desired_retention=0.8, maximum_interval=30, enable_fuzzing=False
    ),
    "no_steps": SchedulerConfig(
        learning_steps=(),
        relearning_steps=(),
        maximum_interval=365,
        enable_fuzzing=False,
    ),
}


@dataclass(frozen=True, slots=True)
class _Case:
    """One review, its configuration, and what py-fsrs 6.3.2 answered."""

    label: str
    config: str
    #: ``(state, step, stability, difficulty)`` before the review.
    card: tuple[int, int | None, float | None, float | None]
    rating: int
    elapsed_engine_days: int
    #: ``(state_after, step_after, stability_after, difficulty_after,
    #: interval_days, interval_seconds)``.
    expected: tuple[int, int | None, float, float, int, int]


def _case(
    label: str,
    config: str,
    state: int,
    step: int | None,
    stability: float | None,
    difficulty: float | None,
    rating: int,
    elapsed: int,
    expected: tuple[int, int | None, float, float, int, int],
) -> _Case:
    return _Case(
        label=label,
        config=config,
        card=(state, step, stability, difficulty),
        rating=rating,
        elapsed_engine_days=elapsed,
        expected=expected,
    )


# Regenerated with `uv run python docs/plans/progress/phase-5-cases.py`.
_CASES: Final = (
    _case("new-good", "default", 0, 0, None, None, 3, 0, (1, 1, 2.3065, 2.118103970459016, 0, 600)),
    _case("new-easy", "default", 0, 0, None, None, 4, 0, (2, None, 8.2956, 1.0, 8, 691200)),
    _case(
        "learning-first-step",
        "default",
        1,
        0,
        0.212,
        5.0,
        3,
        0,
        (1, 1, 0.24668918777567272, 4.9902283692968386, 0, 600),
    ),
    _case(
        "learning-past-the-end",
        "default",
        1,
        2,
        2.3065,
        5.0,
        3,
        1,
        (2, None, 5.690102370992492, 4.9902283692968386, 6, 518400),
    ),
    _case(
        "review-next-day",
        "default",
        2,
        None,
        10.0,
        5.0,
        3,
        10,
        (2, None, 32.02672948198672, 4.9902283692968386, 32, 2764800),
    ),
    _case(
        "review-lapse",
        "default",
        2,
        None,
        10.0,
        5.0,
        1,
        1,
        (3, 0, 1.208647407087057, 8.341762369296838, 0, 600),
    ),
    _case(
        "relearning-again",
        "default",
        3,
        0,
        5.0,
        7.0,
        1,
        2,
        (3, 0, 0.8597421983796936, 8.999148769296838, 0, 600),
    ),
    _case(
        "relearning-past-the-end",
        "default",
        3,
        2,
        5.0,
        7.0,
        3,
        3,
        (2, None, 10.603168101224373, 6.988228369296839, 11, 950400),
    ),
    _case(
        "maximum-interval-clamp",
        "retention",
        2,
        None,
        1000.0,
        1.0,
        4,
        4000,
        (2, None, 8296.412726602397, 1.0, 30, 2592000),
    ),
    _case("empty-steps", "no_steps", 1, 0, 0.5, 3.0, 2, 0, (2, None, 0.5, 5.338302169296838, 1, 86400)),
    _case(
        "minimum-stability",
        "retention",
        2,
        None,
        0.001,
        10.0,
        2,
        0,
        (2, None, 0.001, 9.985228369296838, 1, 86400),
    ),
)


def _bits(value: float) -> bytes:
    return struct.pack("<d", value)


def _matches(want: object, got: object) -> bool:
    """Bit-exact for floats, ordinary equality for everything else."""
    if isinstance(want, float) and isinstance(got, float):
        return _bits(want) == _bits(got)
    return want == got


def _build_card(case: _Case) -> Card:
    state, step, stability, difficulty = case.card
    if state == int(State.NEW):
        return Card(
            id=_CARD,
            user_id=_USER,
            preset_id=_PRESET,
            state=State.NEW,
            step=0,
            stability=None,
            difficulty=None,
            due=_AT,
            last_review=None,
            created_at=_START,
            updated_at=_AT,
        )
    return Card(
        id=_CARD,
        user_id=_USER,
        preset_id=_PRESET,
        state=State(state),
        step=step,
        stability=stability,
        difficulty=difficulty,
        due=_AT,
        last_review=_AT - timedelta(days=1),
        created_at=_START,
        updated_at=_AT,
        reps=1,
    )


def _compare(case: _Case, engine: RustFsrsEngine) -> list[str]:
    card = _build_card(case)
    config = _CONFIGS[case.config]
    outcome = engine.review(
        card,
        Rating(case.rating),
        _AT,
        case.elapsed_engine_days,
        case.elapsed_engine_days,
        config,
        fuzzing=False,
    )
    actual: tuple[int, int | None, float, float, int, int] = (
        int(outcome.state_after),
        outcome.step_after,
        outcome.stability_after,
        outcome.difficulty_after,
        outcome.interval_days,
        outcome.interval_seconds,
    )
    labels = (
        "state_after",
        "step_after",
        "stability_after",
        "difficulty_after",
        "interval_days",
        "interval_seconds",
    )
    problems: list[str] = []
    for label, want, got in zip(labels, case.expected, actual, strict=True):
        if not _matches(want, got):
            problems.append(f"{label}: expected {want!r}, got {got!r}")
    return problems


def run(engine: RustFsrsEngine) -> int:
    """Run every hard-coded case; return ``0`` on exact agreement else ``4``."""
    failures = 0
    width = max(len(case.label) for case in _CASES)
    for index, case in enumerate(_CASES, start=1):
        problems = _compare(case, engine)
        status = "ok" if not problems else "FAILED"
        print(f"case {index:>2} {case.label:<{width}}  {status}")
        for problem in problems:
            print(f"        {problem}")
        failures += bool(problems)

    total = len(_CASES)
    if failures:
        print(
            f"selfcheck: {total - failures}/{total} cases match py-fsrs 6.3.2 "
            f"({failures} failed)"
        )
        return EXIT_MISMATCH
    print(f"selfcheck: {total}/{total} cases match py-fsrs 6.3.2")
    return EXIT_OK
