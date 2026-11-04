"""Generate the literal expectations embedded in ``fsrs_core.cli.main``.

Run once, from the project root, with the dev dependencies installed::

    uv run python docs/plans/progress/phase-5-cases.py

The values come from ``ReferencePyFsrsEngine`` (py-fsrs 6.3.2). They are pasted
into ``_SELFCHECK_CASES`` so that ``fsrs-full selfcheck`` can verify the native
engine without importing py-fsrs at run time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fsrs_core.adapters.fsrs.reference_engine import ReferencePyFsrsEngine
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.ids import CardId, PresetId, UserId

AT = datetime(2026, 1, 11, 9, 0, tzinfo=UTC)
START = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)

USER = UserId(UUID(int=1))
PRESET = PresetId(UUID(int=2))
CARD = CardId(UUID(int=3))

CONFIGS = {
    "default": SchedulerConfig(enable_fuzzing=False),
    "retention": SchedulerConfig(
        desired_retention=0.8, maximum_interval=30, enable_fuzzing=False
    ),
    "no_steps": SchedulerConfig(
        learning_steps=(), relearning_steps=(), maximum_interval=365, enable_fuzzing=False
    ),
}

# (label, config key, state, step, stability, difficulty, rating, elapsed)
CASES = (
    ("new-good", "default", State.NEW, 0, None, None, Rating.GOOD, 0),
    ("new-easy", "default", State.NEW, 0, None, None, Rating.EASY, 0),
    ("learning-first-step", "default", State.LEARNING, 0, 0.212, 5.0, Rating.GOOD, 0),
    ("learning-past-the-end", "default", State.LEARNING, 2, 2.3065, 5.0, Rating.GOOD, 1),
    ("review-next-day", "default", State.REVIEW, None, 10.0, 5.0, Rating.GOOD, 10),
    ("review-lapse-same-day", "default", State.REVIEW, None, 10.0, 5.0, Rating.AGAIN, 1),
    ("relearning-again", "default", State.RELEARNING, 0, 5.0, 7.0, Rating.AGAIN, 2),
    ("relearning-past-the-end", "default", State.RELEARNING, 2, 5.0, 7.0, Rating.GOOD, 3),
    ("maximum-interval-clamp", "retention", State.REVIEW, None, 1000.0, 1.0, Rating.EASY, 4000),
    ("empty-steps", "no_steps", State.LEARNING, 0, 0.5, 3.0, Rating.HARD, 0),
    ("minimum-stability", "retention", State.REVIEW, None, 0.001, 10.0, Rating.HARD, 0),
)


def build_card(
    state: State,
    step: int | None,
    stability: float | None,
    difficulty: float | None,
) -> Card:
    if state is State.NEW:
        return Card(
            id=CARD,
            user_id=USER,
            preset_id=PRESET,
            state=State.NEW,
            step=0,
            stability=None,
            difficulty=None,
            due=AT,
            last_review=None,
            created_at=START,
            updated_at=AT,
        )
    return Card(
        id=CARD,
        user_id=USER,
        preset_id=PRESET,
        state=state,
        step=step,
        stability=stability,
        difficulty=difficulty,
        due=AT,
        last_review=AT - timedelta(days=1),
        created_at=START,
        updated_at=AT,
        reps=1,
    )


def main() -> None:
    engine = ReferencePyFsrsEngine()
    for label, key, state, step, stability, difficulty, rating, elapsed in CASES:
        config = CONFIGS[key]
        card = build_card(state, step, stability, difficulty)
        outcome = engine.review(card, rating, AT, elapsed, elapsed, config, fuzzing=False)
        print(f"    # {label}")
        print("    SelfCheckCase(")
        print(f"        label={label!r},")
        print(f"        config={key!r},")
        print(
            "        card=("
            f"{int(state)}, {step!r}, {stability!r}, {difficulty!r}"
            "),"
        )
        print(f"        rating={int(rating)},")
        print(f"        elapsed_engine_days={elapsed},")
        print("        expected=(")
        print(f"            {int(outcome.state_after)},")
        print(f"            {outcome.step_after!r},")
        print(f"            {outcome.stability_after!r},")
        print(f"            {outcome.difficulty_after!r},")
        print(f"            {outcome.interval_days},")
        print(f"            {outcome.interval_seconds},")
        print("        ),")
        print("    ),")


if __name__ == "__main__":
    main()
