"""Adversarial scheduler cases, Phase 6 (S6).

The frozen corpus is broad but regular. These are the cases an independent
verifier writes to break a port: exact step boundaries, empty step lists, the
maximum-interval floor, the extremes of every input domain, ten consecutive
lapses, and -- most importantly -- floating-point *ties*, where a
round-half-away-from-zero implementation silently disagrees with Python's
round-half-to-even (trap T1).

Every case is asserted twice:

1. **Structurally**, against a formula transcribed here from the published
   FSRS-6 specification (``math.e ** x``, Python's ``round``, the reference's
   evaluation order). This is the independent oracle: it does not call the Rust
   code or the adapter.
2. **Exactly**, field by field, against ``ReferencePyFsrsEngine`` (the vendored
   adapter over ``py-fsrs 6.3.2``), with floats compared by ``struct.pack``.

Anything that disagrees with either is a defect; nothing here tolerates a
difference.
"""

from __future__ import annotations

import itertools
import math
import struct
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from fsrs_core import _native
from fsrs_core.adapters.fsrs.engine import RustFsrsEngine
from fsrs_core.adapters.fsrs.reference_engine import ReferencePyFsrsEngine
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.ids import CardId, PresetId, UserId

AT = datetime(2026, 3, 1, 8, 30, tzinfo=UTC)

SECOND = 1_000_000
MINUTE = 60 * SECOND
DAY = 86_400 * SECOND

USER = UserId(UUID("00000000-0000-0000-0000-0000000000f1"))
PRESET = PresetId(UUID("00000000-0000-0000-0000-0000000000f2"))
CARD = CardId(UUID("00000000-0000-0000-0000-0000000000f3"))

RUST = RustFsrsEngine()
REFERENCE = ReferencePyFsrsEngine()


# --------------------------------------------------------------------------- #
# The independent oracle: the FSRS-6 formulas, transcribed
# --------------------------------------------------------------------------- #

W = DEFAULT_FSRS6_PARAMETERS
DECAY = -W[20]
FACTOR = 0.9 ** (1 / DECAY) - 1


def bit(value: float) -> bytes:
    return struct.pack("<d", value)


def clamp_stability(value: float) -> float:
    return max(value, 0.001)


def clamp_difficulty(value: float) -> float:
    return min(max(value, 1.0), 10.0)


def oracle_retrievability(stability: float, elapsed: int) -> float:
    return (1 + FACTOR * max(0, elapsed) / stability) ** DECAY


def oracle_short_term_stability(stability: float, rating: int) -> float:
    increase = (math.e ** (W[17] * (rating - 3 + W[18]))) * (stability ** -W[19])
    if rating in (2, 3, 4):
        increase = max(increase, 1.0)
    return clamp_stability(stability * increase)


def oracle_forget_stability(difficulty: float, stability: float, r: float) -> float:
    long_term = (
        W[11]
        * (difficulty ** -W[12])
        * (((stability + 1) ** W[13]) - 1)
        * (math.e ** ((1 - r) * W[14]))
    )
    short_term = stability / (math.e ** (W[17] * W[18]))
    return min(long_term, short_term)


def oracle_recall_stability(
    difficulty: float, stability: float, r: float, rating: int
) -> float:
    hard_penalty = W[15] if rating == 2 else 1
    easy_bonus = W[16] if rating == 4 else 1
    return stability * (
        1
        + (math.e ** W[8])
        * (11 - difficulty)
        * (stability ** -W[9])
        * ((math.e ** ((1 - r) * W[10])) - 1)
        * hard_penalty
        * easy_bonus
    )


def oracle_next_stability(
    difficulty: float, stability: float, r: float, rating: int
) -> float:
    if rating == 1:
        return clamp_stability(oracle_forget_stability(difficulty, stability, r))
    return clamp_stability(oracle_recall_stability(difficulty, stability, r, rating))


def oracle_initial_difficulty(rating: int, *, clamp: bool) -> float:
    value = W[4] - (math.e ** (W[5] * (rating - 1))) + 1
    return clamp_difficulty(value) if clamp else value


def oracle_next_difficulty(difficulty: float, rating: int) -> float:
    arg_1 = oracle_initial_difficulty(4, clamp=False)
    delta = -(W[6] * (rating - 3))
    arg_2 = difficulty + (10.0 - difficulty) * delta / 9.0
    return clamp_difficulty(W[7] * arg_1 + (1 - W[7]) * arg_2)


def oracle_next_interval(
    stability: float, *, retention: float = 0.9, maximum: int = 36500
) -> int:
    raw = (stability / FACTOR) * ((retention ** (1 / DECAY)) - 1)
    return min(max(round(raw), 1), maximum)


def oracle_raw_interval(stability: float, *, retention: float = 0.9) -> float:
    """The pre-rounding interval: used to prove a case really is a tie."""
    return (stability / FACTOR) * ((retention ** (1 / DECAY)) - 1)


# --------------------------------------------------------------------------- #
# Harness
# --------------------------------------------------------------------------- #


def config(
    *,
    parameters: tuple[float, ...] = DEFAULT_FSRS6_PARAMETERS,
    retention: float = 0.9,
    learning_steps: tuple[timedelta, ...] = (timedelta(minutes=1), timedelta(minutes=10)),
    relearning_steps: tuple[timedelta, ...] = (timedelta(minutes=10),),
    maximum_interval: int = 36500,
    fuzzing: bool = False,
) -> SchedulerConfig:
    return SchedulerConfig(
        parameters=parameters,
        desired_retention=retention,
        learning_steps=learning_steps,
        relearning_steps=relearning_steps,
        maximum_interval=maximum_interval,
        enable_fuzzing=fuzzing,
    )


def card(
    state: State,
    *,
    step: int | None = None,
    stability: float | None = None,
    difficulty: float | None = None,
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
            created_at=AT,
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
        created_at=AT,
        updated_at=AT,
        reps=3,
        lapses=0,
    )


def review(
    state: State,
    rating: int,
    elapsed: int,
    cfg: SchedulerConfig,
    *,
    step: int | None = None,
    stability: float | None = None,
    difficulty: float | None = None,
) -> tuple[ReviewOutcome, ReviewOutcome]:
    """Run one review through the reference engine and the Rust engine."""
    domain_card = card(state, step=step, stability=stability, difficulty=difficulty)
    expected = REFERENCE.review(
        domain_card,
        Rating(rating),
        AT,
        elapsed,
        elapsed,
        cfg,
        fuzzing=False,
    )
    actual = RUST.review(
        domain_card,
        Rating(rating),
        AT,
        elapsed,
        elapsed,
        cfg,
        fuzzing=False,
    )
    return expected, actual


def assert_identical(expected: ReviewOutcome, actual: ReviewOutcome, context: str) -> None:
    """Every observable field, by the parity contract."""
    assert actual.state_after is expected.state_after, f"{context}: state_after"
    assert actual.step_after == expected.step_after, f"{context}: step_after"
    assert bit(actual.stability_after) == bit(expected.stability_after), (
        f"{context}: stability_after {actual.stability_after!r} != {expected.stability_after!r}"
    )
    assert bit(actual.difficulty_after) == bit(expected.difficulty_after), (
        f"{context}: difficulty_after {actual.difficulty_after!r}"
        f" != {expected.difficulty_after!r}"
    )
    assert actual.due_raw == expected.due_raw, f"{context}: due_raw"
    assert actual.interval_days == expected.interval_days, f"{context}: interval_days"
    assert actual.interval_seconds == expected.interval_seconds, f"{context}: interval_seconds"


def run_both(
    state: State,
    rating: int,
    elapsed: int,
    cfg: SchedulerConfig,
    *,
    step: int | None = None,
    stability: float | None = None,
    difficulty: float | None = None,
) -> ReviewOutcome:
    """``review`` plus the parity assertion; returns the Rust outcome."""
    context = f"{state.name} rating={rating} elapsed={elapsed} step={step}"
    expected, actual = review(
        state,
        rating,
        elapsed,
        cfg,
        step=step,
        stability=stability,
        difficulty=difficulty,
    )
    assert_identical(expected, actual, context)
    return actual


# --------------------------------------------------------------------------- #
# 1. Same-day vs next-day on an existing Review card
# --------------------------------------------------------------------------- #


def test_review_same_day_uses_the_short_term_formula_and_next_day_does_not() -> None:
    cfg = config()
    same_day = run_both(State.REVIEW, 3, 0, cfg, stability=10.0, difficulty=5.0)
    next_day = run_both(State.REVIEW, 3, 1, cfg, stability=10.0, difficulty=5.0)

    assert bit(same_day.stability_after) == bit(oracle_short_term_stability(10.0, 3))
    r = oracle_retrievability(10.0, 1)
    assert bit(next_day.stability_after) == bit(oracle_next_stability(5.0, 10.0, r, 3))

    # The two paths are genuinely different answers, not a rounding wobble.
    assert bit(same_day.stability_after) != bit(next_day.stability_after)

    # Difficulty never depends on the elapsed count.
    assert bit(same_day.difficulty_after) == bit(oracle_next_difficulty(5.0, 3))
    assert bit(next_day.difficulty_after) == bit(oracle_next_difficulty(5.0, 3))

    # A same-day review is still a Review-state interval, in whole days.
    assert same_day.state_after is State.REVIEW
    assert same_day.interval_seconds % 86_400 == 0
    assert same_day.interval_days == oracle_next_interval(same_day.stability_after)


@pytest.mark.parametrize("rating", [1, 2, 3, 4])
def test_same_day_path_is_hit_for_every_rating(rating: int) -> None:
    cfg = config()
    outcome = run_both(State.REVIEW, rating, 0, cfg, stability=7.5, difficulty=4.25)
    assert bit(outcome.stability_after) == bit(oracle_short_term_stability(7.5, rating))


# --------------------------------------------------------------------------- #
# 2. step == len(steps) and step == len(steps) + 5
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("step", [2, 7])
@pytest.mark.parametrize("rating", [2, 3, 4])
def test_learning_step_at_and_past_the_end_graduates(step: int, rating: int) -> None:
    """A card scheduled by a scheduler with more steps keeps working."""
    cfg = config(learning_steps=(timedelta(minutes=1), timedelta(minutes=10)))
    assert len(cfg.learning_steps) == 2

    outcome = run_both(
        State.LEARNING, rating, 3, cfg, step=step, stability=4.0, difficulty=5.0
    )
    assert outcome.state_after is State.REVIEW, (
        f"step {step} (len {len(cfg.learning_steps)}) must graduate on rating {rating}"
    )
    assert outcome.step_after is None
    assert outcome.interval_seconds % 86_400 == 0
    assert outcome.interval_days == oracle_next_interval(outcome.stability_after)
    assert outcome.interval_seconds == outcome.interval_days * 86_400


@pytest.mark.parametrize("step", [2, 7])
def test_learning_step_at_and_past_the_end_still_restarts_on_again(step: int) -> None:
    """``Again`` is exempt from the past-the-end guard: it restarts at step 0."""
    cfg = config(learning_steps=(timedelta(minutes=1), timedelta(minutes=10)))
    outcome = run_both(
        State.LEARNING, 1, 3, cfg, step=step, stability=4.0, difficulty=5.0
    )
    assert outcome.state_after is State.LEARNING
    assert outcome.step_after == 0
    assert outcome.interval_seconds * SECOND == MINUTE
    assert outcome.interval_days == 0


@pytest.mark.parametrize("step", [1, 6])
@pytest.mark.parametrize("rating", [2, 3, 4])
def test_relearning_step_at_and_past_the_end_graduates(step: int, rating: int) -> None:
    cfg = config(relearning_steps=(timedelta(minutes=10),))
    assert len(cfg.relearning_steps) == 1

    outcome = run_both(
        State.RELEARNING, rating, 3, cfg, step=step, stability=4.0, difficulty=5.0
    )
    assert outcome.state_after is State.REVIEW
    assert outcome.step_after is None
    assert outcome.interval_days == oracle_next_interval(outcome.stability_after)


# --------------------------------------------------------------------------- #
# 3. Empty step lists
# --------------------------------------------------------------------------- #


def test_review_lapse_with_no_relearning_steps_stays_in_review() -> None:
    cfg = config(relearning_steps=())
    outcome = run_both(State.REVIEW, 1, 3, cfg, stability=10.0, difficulty=5.0)

    assert outcome.state_after is State.REVIEW
    assert outcome.step_after is None
    r = oracle_retrievability(10.0, 3)
    assert bit(outcome.stability_after) == bit(
        oracle_next_stability(5.0, 10.0, r, 1)
    )
    assert outcome.interval_seconds == oracle_next_interval(outcome.stability_after) * 86_400


def test_learning_steps_are_irrelevant_once_a_card_is_in_review() -> None:
    """The same Review card with and without learning steps behaves identically."""
    empty = run_both(
        State.REVIEW, 1, 3, config(learning_steps=(), relearning_steps=()),
        stability=10.0, difficulty=5.0,
    )
    configured = run_both(
        State.REVIEW, 1, 3, config(relearning_steps=()),
        stability=10.0, difficulty=5.0,
    )
    assert empty.state_after is configured.state_after is State.REVIEW
    assert empty.interval_seconds == configured.interval_seconds
    assert bit(empty.stability_after) == bit(configured.stability_after)


@pytest.mark.parametrize("rating", [1, 2, 3, 4])
def test_new_card_with_no_learning_steps_graduates_on_every_rating(rating: int) -> None:
    cfg = config(learning_steps=(), relearning_steps=())
    outcome = run_both(State.NEW, rating, 0, cfg)

    assert outcome.state_after is State.REVIEW
    assert outcome.step_after is None
    assert bit(outcome.stability_after) == bit(clamp_stability(W[rating - 1]))
    assert bit(outcome.difficulty_after) == bit(oracle_initial_difficulty(rating, clamp=True))
    assert outcome.interval_days == oracle_next_interval(outcome.stability_after)


@pytest.mark.parametrize("rating", [1, 2, 3, 4])
def test_relearning_with_no_relearning_steps_graduates_on_every_rating(rating: int) -> None:
    cfg = config(relearning_steps=())
    outcome = run_both(
        State.RELEARNING, rating, 2, cfg, step=0, stability=5.0, difficulty=5.0
    )
    assert outcome.state_after is State.REVIEW
    assert outcome.step_after is None


# --------------------------------------------------------------------------- #
# 4. maximum_interval = 1
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("rating", [1, 2, 3, 4])
@pytest.mark.parametrize("stability", [0.001, 1.0, 1000.0])
def test_maximum_interval_of_one_day_caps_every_review_interval(
    rating: int, stability: float
) -> None:
    cfg = config(maximum_interval=1, relearning_steps=())
    outcome = run_both(State.REVIEW, rating, 30, cfg, stability=stability, difficulty=5.0)

    assert outcome.state_after is State.REVIEW
    assert outcome.interval_days == 1
    assert outcome.interval_seconds == 86_400
    assert outcome.due_raw == AT + timedelta(days=1)


def test_maximum_interval_does_not_clamp_a_learning_step() -> None:
    """Only Review-state intervals are capped; ``timedelta`` steps are not."""
    cfg = config(
        maximum_interval=1,
        relearning_steps=(timedelta(minutes=10),),
    )
    outcome = run_both(State.REVIEW, 1, 3, cfg, stability=10.0, difficulty=5.0)
    assert outcome.state_after is State.RELEARNING
    assert outcome.interval_days == 0
    assert outcome.interval_seconds == 600


def test_maximum_interval_of_one_day_survives_fuzzing() -> None:
    cfg = config(maximum_interval=1, relearning_steps=(), fuzzing=True)
    fuzzed = _native.review(
        2, None, 1000.0, 5.0, 3, 30,
        cfg.parameters, cfg.desired_retention, [], [], 1, True, 0.999_999,
    )
    assert fuzzed[4] == DAY
    assert _native.fuzz_range(3, 1) == (1, 1)


# --------------------------------------------------------------------------- #
# 5. Extreme stability
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("rating", [1, 2, 3, 4])
def test_minimum_stability_still_produces_a_one_day_interval(rating: int) -> None:
    # No relearning steps, so a lapse stays in Review and the interval formula is
    # the thing under test (with steps, ``Again`` correctly returns 10 minutes).
    cfg = config(relearning_steps=())
    outcome = run_both(State.REVIEW, rating, 30, cfg, stability=0.001, difficulty=5.0)

    assert outcome.interval_days == 1
    assert outcome.interval_seconds == 86_400
    assert outcome.stability_after >= 0.001
    assert math.isfinite(outcome.stability_after)
    r = oracle_retrievability(0.001, 30)
    assert bit(outcome.stability_after) == bit(
        oracle_next_stability(5.0, 0.001, r, rating)
    )


@pytest.mark.parametrize("rating", [1, 2, 3, 4])
@pytest.mark.parametrize("maximum", [1, 30, 365, 36500])
def test_huge_stability_is_capped_by_the_maximum_interval(
    rating: int, maximum: int
) -> None:
    cfg = config(maximum_interval=maximum, relearning_steps=())
    outcome = run_both(
        State.REVIEW, rating, 365, cfg, stability=1e9, difficulty=5.0
    )
    assert math.isfinite(outcome.stability_after)
    assert outcome.stability_after >= 0.001
    assert outcome.interval_days == min(
        oracle_next_interval(outcome.stability_after), maximum
    )

    if rating == 1:
        # A lapse forgets almost all of a huge stability: the long-term term of
        # ``_next_forget_stability`` is ~311 days here, so the cap does not always
        # bite. Pinned because "stability 1e9 implies the maximum interval" is false.
        assert outcome.stability_after < 1e9
        assert oracle_next_interval(outcome.stability_after) < 1000
    else:
        assert outcome.interval_days == maximum
        assert outcome.interval_seconds == maximum * 86_400


def test_same_day_review_of_a_huge_stability_card_is_not_clamped_to_stability() -> None:
    """The stability clamp is a floor, never a ceiling."""
    outcome = run_both(State.REVIEW, 3, 0, config(), stability=1e9, difficulty=5.0)
    assert outcome.stability_after >= 1e9
    assert outcome.interval_days == 36500


# --------------------------------------------------------------------------- #
# 6. Difficulty exactly at its bounds
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("difficulty", [1.0, 10.0])
@pytest.mark.parametrize("rating", [1, 2, 3, 4])
def test_difficulty_at_the_bounds_stays_inside_them(
    difficulty: float, rating: int
) -> None:
    outcome = run_both(
        State.REVIEW, rating, 10, config(), stability=10.0, difficulty=difficulty
    )
    assert 1.0 <= outcome.difficulty_after <= 10.0
    assert bit(outcome.difficulty_after) == bit(oracle_next_difficulty(difficulty, rating))


def test_difficulty_of_one_and_ten_move_in_the_expected_direction() -> None:
    easy_from_easy = oracle_next_difficulty(1.0, 4)
    again_from_easy = oracle_next_difficulty(1.0, 1)

    # At the floor the linear damping is still active, so the rating matters.
    assert easy_from_easy >= 1.0
    assert again_from_easy > easy_from_easy

    # At the ceiling ``(10 - difficulty) == 0``, so the damping term vanishes and
    # every rating produces the same mean reversion. Pinned because it is easy to
    # "expect" a direction here and be wrong.
    assert oracle_next_difficulty(10.0, 1) == oracle_next_difficulty(10.0, 4)

    for difficulty, rating in ((1.0, 1), (1.0, 4), (10.0, 1), (10.0, 4)):
        outcome = run_both(
            State.REVIEW, rating, 10, config(), stability=10.0, difficulty=difficulty
        )
        assert 1.0 <= outcome.difficulty_after <= 10.0
        assert bit(outcome.difficulty_after) == bit(oracle_next_difficulty(difficulty, rating))


# --------------------------------------------------------------------------- #
# 7. desired_retention extremes
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("retention", [0.7, 0.99])
def test_retention_extremes_match_the_formula(retention: float) -> None:
    cfg = config(retention=retention)
    outcome = run_both(State.REVIEW, 3, 10, cfg, stability=10.0, difficulty=5.0)
    assert outcome.interval_days == oracle_next_interval(
        outcome.stability_after, retention=retention
    )


def test_higher_retention_yields_a_shorter_interval() -> None:
    low = run_both(State.REVIEW, 3, 10, config(retention=0.7), stability=10.0, difficulty=5.0)
    high = run_both(State.REVIEW, 3, 10, config(retention=0.99), stability=10.0, difficulty=5.0)

    assert bit(low.stability_after) == bit(high.stability_after), (
        "retention must not change the memory update"
    )
    assert high.interval_days < low.interval_days
    assert high.interval_days >= 1


# --------------------------------------------------------------------------- #
# 8. Ten lapses in a row
# --------------------------------------------------------------------------- #


def test_ten_lapses_in_a_row_match_the_reference_at_every_step() -> None:
    """No relearning steps, so every ``Again`` is a pure review lapse."""
    cfg = config(relearning_steps=())
    stability = 10.0
    difficulty = 5.0
    stabilities: list[float] = []

    for _ in range(10):
        result = run_both(
            State.REVIEW, 1, 1, cfg, stability=stability, difficulty=difficulty
        )
        assert result.state_after is State.REVIEW
        assert result.step_after is None
        assert result.stability_after >= 0.001
        assert result.interval_days >= 1

        stabilities.append(result.stability_after)
        stability = result.stability_after
        difficulty = result.difficulty_after

    assert all(
        later < earlier for earlier, later in itertools.pairwise(stabilities)
    ), stabilities
    # The floor is a floor: the tenth lapse is still a legal stability.
    assert stabilities[-1] >= 0.001
    # Difficulty climbs towards 10 rather than wandering.
    assert difficulty > 5.0


# --------------------------------------------------------------------------- #
# 9. Round-half-to-even (trap T1)
# --------------------------------------------------------------------------- #


TIES = (2.5, 4.5, 6.5, 10.5, 12.5)


@pytest.mark.parametrize("tie", TIES)
def test_next_interval_rounds_an_exact_tie_to_even(tie: float) -> None:
    """``w[3]`` is the Easy initial stability, so the tie is an input, not luck.

    With ``desired_retention == 0.9`` the two factors in ``_next_interval`` are
    the same f64, so ``(stability / FACTOR) * (0.9 ** (1 / DECAY) - 1)`` is
    exactly ``stability``. That makes a stability of ``x.5`` a genuine tie.
    """
    assert oracle_raw_interval(tie) == tie, "the case must be an exact tie"

    parameters = (W[0], W[1], W[2], tie) + W[4:]
    cfg = config(parameters=parameters, learning_steps=(), relearning_steps=())
    outcome = run_both(State.NEW, 4, 0, cfg)

    assert outcome.state_after is State.REVIEW
    assert bit(outcome.stability_after) == bit(tie)
    assert outcome.interval_days == round(tie), (
        f"Python round({tie}) is {round(tie)}; ties go to even"
    )
    # A half-away-from-zero implementation (Rust's f64::round) would answer this:
    assert outcome.interval_days != int(tie + 0.5), (
        f"{tie} rounded away from zero would be {int(tie + 0.5)}"
    )
    assert outcome.interval_seconds == outcome.interval_days * 86_400


def test_the_tie_test_would_catch_a_half_away_from_zero_port() -> None:
    """Guard the guard: at least one tie must distinguish the two roundings."""
    assert any(round(tie) != int(tie + 0.5) for tie in TIES)


# --------------------------------------------------------------------------- #
# 10 + 11. Fuzzing: the reference's own high-bound overshoot, and tie rounding
# --------------------------------------------------------------------------- #

#: ``w[3]`` = 3.0 makes a new Easy card graduate with exactly a three-day interval.
THREE_DAY_PARAMETERS = (W[0], W[1], W[2], 3.0) + W[4:]


def _fuzzable_config(maximum_interval: int = 36500) -> SchedulerConfig:
    return config(
        parameters=THREE_DAY_PARAMETERS,
        learning_steps=(),
        relearning_steps=(),
        maximum_interval=maximum_interval,
    )


def _fuzzed_interval(draw: float, maximum_interval: int = 36500) -> int:
    """The native fuzzed interval, in days, for a guaranteed three-day interval."""
    state, step, _, _, micros = _native.review(
        0, 0, None, None, 4, 0,
        THREE_DAY_PARAMETERS, 0.9, [], [], maximum_interval, True, draw,
    )
    assert (state, step) == (2, None)
    assert micros % DAY == 0
    return micros // DAY


def test_the_unfuzzed_interval_of_the_fuzz_cases_is_three_days() -> None:
    plain = _native.review(
        0, 0, None, None, 4, 0,
        THREE_DAY_PARAMETERS, 0.9, [], [], 36500, False, None,
    )
    assert plain[4] == 3 * DAY
    assert _native.fuzz_range(3, 36500) == (2, 4)


def test_fuzzing_can_return_one_day_past_the_high_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    """``py-fsrs`` draws ``random()*(hi-lo+1)+lo`` and only clamps to the maximum.

    With ``lo=2``, ``hi=4``, a draw near 1.0 rounds to 5 -- one past ``hi``.
    This is reference behaviour, pinned deliberately: "fixing" it would be the
    divergence.
    """
    import fsrs.scheduler as fsrs_scheduler

    monkeypatch.setattr(fsrs_scheduler, "random", lambda: 0.999_999)

    import fsrs

    plain = 3
    expected = fsrs.Scheduler(enable_fuzzing=True, maximum_interval=36500)._get_fuzzed_interval(
        interval=timedelta(days=plain)
    ).days
    assert expected == 5, expected

    assert _fuzzed_interval(0.999_999) == 5
    # The maximum interval is the only thing that stops it.
    assert _fuzzed_interval(0.999_999, maximum_interval=4) == 4
    assert _fuzzed_interval(0.999_999, maximum_interval=3) == 3


@pytest.mark.parametrize(
    ("draw", "tie", "ties_even", "half_away"),
    [
        (1 / 6, 2.5, 2, 3),
        (5 / 6, 4.5, 4, 5),
    ],
)
def test_fuzzed_interval_rounds_an_exact_tie_to_even(
    draw: float, tie: float, ties_even: int, half_away: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``min(round(fuzzed), maximum_interval)`` uses Python's ``round`` too."""
    low, high = _native.fuzz_range(3, 36500)
    raw = draw * (high - low + 1) + low
    assert raw == tie, f"the draw must land exactly on {tie}, got {raw!r}"
    assert round(tie) == ties_even != half_away

    import fsrs.scheduler as fsrs_scheduler

    monkeypatch.setattr(fsrs_scheduler, "random", lambda: draw)
    import fsrs

    expected = fsrs.Scheduler(enable_fuzzing=True, maximum_interval=36500)._get_fuzzed_interval(
        interval=timedelta(days=3)
    ).days
    assert expected == ties_even, expected
    assert _fuzzed_interval(draw) == ties_even
    assert _fuzzed_interval(draw) != half_away


def test_fuzzing_never_touches_a_learning_step() -> None:
    """A card mid-learning keeps its exact step interval, fuzzing or not."""
    steps = [10 * MINUTE, 60 * MINUTE]
    for draw in (0.0, 0.5, 0.999_999):
        state, step, _, _, micros = _native.review(
            0, 0, None, None, 3, 0,
            DEFAULT_FSRS6_PARAMETERS, 0.9, steps, steps, 36500, True, draw,
        )
        assert (state, step) == (1, 1)
        assert micros == 60 * MINUTE, f"draw {draw}"
