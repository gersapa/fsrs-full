"""Independent differential, Phase 6 (S6): a second corpus with a fresh seed.

The gate corpus in ``fixtures/scheduler_golden.jsonl`` was generated in Phase 0
from ``random.Random(20260101)``. This module is deliberately **not** that
corpus: it has its own seed, its own parameter draws, its own sampling, its own
chain generator, and it compares the *public engines* (``ReferencePyFsrsEngine``
against ``RustFsrsEngine``) rather than the native module in isolation. A bug that
both the frozen corpus and the native call path shared would still be caught here.

What is generated
-----------------

* ``SINGLE_CASES`` single-review cases: 80% sampled from the plan's cartesian
  matrix (6 parameter vectors, 4 retentions, 5 learning-step sets, 3
  relearning-step sets, 3 maximum intervals, every state/step slot, 6
  stabilities, 3 difficulties, 7 elapsed counts, 4 ratings) and 20% drawn from
  continuous ranges -- log-uniform stability up to 1e6, continuous difficulty,
  exotic elapsed counts and past-the-end steps -- so the corpus is not confined
  to the reference grid.
* ``CHAINS`` legal multi-review chains of 5..30 reviews, produced by actually
  running the reference engine, then replayed through the Rust engine.

Comparison rules are the parity contract in ``AGENTS.md`` section 6: exact ints,
exact ``datetime``, and ``struct.pack('<d', ...)`` bit equality for floats.

Run ``python -m tests.parity.test_independent_differential`` to regenerate the
report and print the counts.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import struct
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from fsrs_core.adapters.fsrs.engine import RustFsrsEngine
from fsrs_core.adapters.fsrs.reference_engine import ReferencePyFsrsEngine
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.ids import CardId, PresetId, UserId

# --------------------------------------------------------------------------- #
# Independent inputs
# --------------------------------------------------------------------------- #

#: Phase 0 used 20260101; this is a different seed, so the sampled subset of the
#: matrix and the random parameter vectors are different too.
SEED = 20261104

#: The gate asks for >= 250,000 single reviews; two thousand extra for margin.
SINGLE_CASES = 252_000

#: Fraction of single cases drawn from continuous ranges instead of the grid.
RANDOM_FRACTION = 0.20

CHAINS = 5_000
MAX_CHAIN_LENGTH = 30

#: Fixed start instants. Never derived from the clock.
START_UTC = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
CHAIN_ORIGIN = datetime(2025, 3, 1, 0, 0, tzinfo=UTC)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
REPORT_PATH = FIXTURES_DIR / "independent_differential_report.json"
FAILURES_PATH = FIXTURES_DIR / "independent_differential_failures.json"

#: ``py-fsrs 6.3.2`` bounds, repeated here so the generator does not depend on
#: the Phase 0 corpus module for anything.
LOWER_BOUNDS = (
    0.001, 0.001, 0.001, 0.001, 1.0, 0.001, 0.001,
    0.001, 0.0, 0.0, 0.001, 0.001, 0.001, 0.001,
    0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.1,
)
UPPER_BOUNDS = (
    100.0, 100.0, 100.0, 100.0, 10.0, 4.0, 4.0,
    0.75, 4.5, 0.8, 3.5, 5.0, 0.25, 0.9,
    4.0, 1.0, 6.0, 2.0, 2.0, 0.8, 0.8,
)

RETENTIONS = (0.70, 0.80, 0.90, 0.95)

LEARNING_STEP_SETS = (
    (),
    (timedelta(minutes=1),),
    (timedelta(minutes=1), timedelta(minutes=10)),
    (timedelta(seconds=10),),
    (timedelta(minutes=1), timedelta(minutes=10), timedelta(days=1)),
)

RELEARNING_STEP_SETS = (
    (),
    (timedelta(minutes=10),),
    (timedelta(minutes=10), timedelta(days=1)),
)

MAXIMUM_INTERVALS = (30, 365, 36500)

STABILITIES = (0.001, 0.1, 1.0, 10.0, 100.0, 1000.0)
DIFFICULTIES = (1.0, 5.0, 10.0)
ELAPSED_DAYS = (0, 1, 2, 7, 30, 365, 4000)
RATINGS = (1, 2, 3, 4)

#: Gaps used while stitching a chain together.
CHAIN_ELAPSED = (0, 1, 1, 2, 3, 7, 14, 30, 90)
CHAIN_RATING_WEIGHTS = (15, 20, 50, 15)

STATE_NEW = int(State.NEW)
STATE_LEARNING = int(State.LEARNING)
STATE_REVIEW = int(State.REVIEW)
STATE_RELEARNING = int(State.RELEARNING)

MICROS_PER_SECOND = 1_000_000
SECONDS_PER_DAY = 86_400
MICROS_PER_DAY = MICROS_PER_SECOND * SECONDS_PER_DAY

MAX_RECORDED_FAILURES = 20

#: Fixed identities so nothing is generated at run time.
_USER_ID = UserId(UUID("00000000-0000-0000-0000-00000000a10a"))
_PRESET_ID = PresetId(UUID("00000000-0000-0000-0000-00000000a10b"))
_CARD_ID = CardId(UUID("00000000-0000-0000-0000-00000000a10c"))


# --------------------------------------------------------------------------- #
# Configuration matrix
# --------------------------------------------------------------------------- #


def parameter_vectors() -> tuple[tuple[float, ...], ...]:
    """Default + three fresh random vectors + both boundary vectors."""
    rng = random.Random(SEED)
    drawn = [
        tuple(
            rng.uniform(lower, upper)
            for lower, upper in zip(LOWER_BOUNDS, UPPER_BOUNDS, strict=True)
        )
        for _ in range(3)
    ]
    return (
        tuple(DEFAULT_FSRS6_PARAMETERS),
        *drawn,
        tuple(UPPER_BOUNDS),
        tuple(LOWER_BOUNDS),
    )


PARAMETER_VECTORS = parameter_vectors()


def _build_configs() -> list[SchedulerConfig]:
    return [
        SchedulerConfig(
            parameters=parameters,
            desired_retention=desired_retention,
            learning_steps=learning_steps,
            relearning_steps=relearning_steps,
            maximum_interval=maximum_interval,
            enable_fuzzing=False,
        )
        for parameters in PARAMETER_VECTORS
        for desired_retention in RETENTIONS
        for learning_steps in LEARNING_STEP_SETS
        for relearning_steps in RELEARNING_STEP_SETS
        for maximum_interval in MAXIMUM_INTERVALS
    ]


#: Built once: ``SchedulerConfig.__post_init__`` validates 21 weights, so
#: rebuilding the matrix inside the chain loop dominated an earlier run.
CONFIGS: list[SchedulerConfig] = _build_configs()


def _state_slots(
    learning_steps: tuple[timedelta, ...],
    relearning_steps: tuple[timedelta, ...],
) -> list[tuple[int, int | None]]:
    """LEARNING 0..len, REVIEW, RELEARNING 0..len (the past-the-end slots)."""
    slots: list[tuple[int, int | None]] = [
        (STATE_LEARNING, index) for index in range(len(learning_steps) + 1)
    ]
    slots.append((STATE_REVIEW, None))
    slots.extend((STATE_RELEARNING, index) for index in range(len(relearning_steps) + 1))
    return slots


@dataclass(frozen=True, slots=True)
class Case:
    """One review input, with no timestamp: the engine takes elapsed days."""

    config: SchedulerConfig
    state: int
    step: int | None
    stability: float | None
    difficulty: float | None
    rating: int
    elapsed_engine_days: int

    def to_json(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "step": self.step,
            "stability": self.stability,
            "difficulty": self.difficulty,
            "rating": self.rating,
            "elapsed_engine_days": self.elapsed_engine_days,
            "desired_retention": self.config.desired_retention,
            "learning_steps_seconds": [
                int(step.total_seconds()) for step in self.config.learning_steps
            ],
            "relearning_steps_seconds": [
                int(step.total_seconds()) for step in self.config.relearning_steps
            ],
            "maximum_interval": self.config.maximum_interval,
            "parameters_sha": _weights_digest(self.config.parameters),
        }


def _weights_digest(parameters: tuple[float, ...]) -> str:
    packed = b"".join(struct.pack("<d", value) for value in parameters)
    return hashlib.sha256(packed).hexdigest()[:12]


def _block_size(learning_steps: tuple[timedelta, ...], relearning_steps: tuple[timedelta, ...]) -> int:
    new_block = len(ELAPSED_DAYS) * len(RATINGS)
    memory_block = len(STABILITIES) * len(DIFFICULTIES) * len(ELAPSED_DAYS) * len(RATINGS)
    return new_block + len(_state_slots(learning_steps, relearning_steps)) * memory_block


def grid_total() -> int:
    return sum(
        _block_size(config.learning_steps, config.relearning_steps) for config in CONFIGS
    )


def iter_grid_cases(selected: set[int] | None) -> list[Case]:
    """Decode the sampled indices into cases, in index order."""
    cases: list[Case] = []
    index = 0
    for config in CONFIGS:
        for elapsed in ELAPSED_DAYS:
            for rating in RATINGS:
                if selected is None or index in selected:
                    cases.append(
                        Case(
                            config=config,
                            state=STATE_NEW,
                            step=0,
                            stability=None,
                            difficulty=None,
                            rating=rating,
                            elapsed_engine_days=elapsed,
                        )
                    )
                index += 1

        for state, step in _state_slots(config.learning_steps, config.relearning_steps):
            for stability in STABILITIES:
                for difficulty in DIFFICULTIES:
                    for elapsed in ELAPSED_DAYS:
                        for rating in RATINGS:
                            if selected is None or index in selected:
                                cases.append(
                                    Case(
                                        config=config,
                                        state=state,
                                        step=step,
                                        stability=stability,
                                        difficulty=difficulty,
                                        rating=rating,
                                        elapsed_engine_days=elapsed,
                                    )
                                )
                            index += 1
    return cases


def random_cases(count: int) -> list[Case]:
    """Continuous, off-grid cases: the part the frozen corpus cannot cover."""
    rng = random.Random(SEED ^ 0x5EED_5EED)
    configs = CONFIGS
    cases: list[Case] = []

    for _ in range(count):
        config = configs[rng.randrange(len(configs))]
        roll = rng.random()

        if roll < 0.10:
            state, step, stability, difficulty = STATE_NEW, 0, None, None
        elif roll < 0.40:
            state = STATE_LEARNING
            step = rng.randrange(0, len(config.learning_steps) + 4)
            stability = 10.0 ** rng.uniform(-3.0, 4.0)
            difficulty = rng.uniform(1.0, 10.0)
        elif roll < 0.75:
            state, step = STATE_REVIEW, None
            stability = 10.0 ** rng.uniform(-3.0, 6.0)
            difficulty = rng.uniform(1.0, 10.0)
        else:
            state = STATE_RELEARNING
            step = rng.randrange(0, len(config.relearning_steps) + 4)
            stability = 10.0 ** rng.uniform(-3.0, 4.0)
            difficulty = rng.uniform(1.0, 10.0)

        cases.append(
            Case(
                config=config,
                state=state,
                step=step,
                stability=stability,
                difficulty=difficulty,
                rating=rng.choice(RATINGS),
                elapsed_engine_days=rng.choice(
                    (0, 0, 1, 1, 2, 3, 5, 10, 30, 90, 365, 1000, 4000, 36500)
                ),
            )
        )
    return cases


def single_cases() -> list[Case]:
    total = grid_total()
    grid_count = SINGLE_CASES - int(SINGLE_CASES * RANDOM_FRACTION)
    if grid_count > total:
        raise AssertionError(f"requested {grid_count} grid cases but only {total} exist")

    rng = random.Random(SEED ^ 0x600D_F00D)
    selected = set(rng.sample(range(total), grid_count))
    return iter_grid_cases(selected) + random_cases(SINGLE_CASES - grid_count)


# --------------------------------------------------------------------------- #
# Cards and replay
# --------------------------------------------------------------------------- #


def build_card(case: Case, at: datetime) -> Card:
    """The domain card a case describes.

    This is a second implementation, written for this module: the Rust engine
    ignores ``last_review`` (it uses ``elapsed_engine_days``) and the reference
    adapter overwrites it with ``synthetic_last_review``, so the value here only
    has to be a legal ``Card``.
    """
    if case.state == STATE_NEW:
        return Card(
            id=_CARD_ID,
            user_id=_USER_ID,
            preset_id=_PRESET_ID,
            state=State.NEW,
            step=0,
            stability=None,
            difficulty=None,
            due=at,
            last_review=None,
            created_at=at,
            updated_at=at,
            reps=0,
            lapses=0,
        )

    last_review = (
        at - timedelta(days=case.elapsed_engine_days)
        if case.elapsed_engine_days >= 1
        else at - timedelta(hours=1)
    )
    return Card(
        id=_CARD_ID,
        user_id=_USER_ID,
        preset_id=_PRESET_ID,
        state=State(case.state),
        step=case.step,
        stability=case.stability,
        difficulty=case.difficulty,
        due=at,
        last_review=last_review,
        created_at=at,
        updated_at=at,
        reps=1,
        lapses=0,
    )


def _float_key(value: float) -> bytes:
    return struct.pack("<d", value)


def _same(left: object, right: object) -> bool:
    if isinstance(left, float) and isinstance(right, float):
        return _float_key(left) == _float_key(right)
    return left == right


def compare_outcome(expected: ReviewOutcome, actual: ReviewOutcome) -> list[str]:
    """Every differing field, by the contract's rules."""
    differences: list[str] = []
    for name in ("state_after", "step_after"):
        if getattr(expected, name) != getattr(actual, name):
            differences.append(
                f"{name}: reference={getattr(expected, name)!r} rust={getattr(actual, name)!r}"
            )
    for name in ("stability_after", "difficulty_after", "due_raw"):
        if not _same(getattr(expected, name), getattr(actual, name)):
            differences.append(
                f"{name}: reference={getattr(expected, name)!r} rust={getattr(actual, name)!r}"
            )
    for name in ("interval_days", "interval_seconds"):
        if getattr(expected, name) != getattr(actual, name):
            differences.append(
                f"{name}: reference={getattr(expected, name)!r} rust={getattr(actual, name)!r}"
            )
    return differences


@dataclass(slots=True)
class Summary:
    singles: int = 0
    chains: int = 0
    reviews: int = 0
    retrievability_checks: int = 0
    mismatches: int = 0
    failures: list[dict[str, Any]] = field(default_factory=list)

    def record(self, kind: str, differences: list[str], context: dict[str, Any]) -> None:
        """Count the differences and keep the first few.

        Called only on a mismatch, so a passing case never pays to render its
        inputs; doing that eagerly cost 200 s on this corpus.
        """
        self.mismatches += len(differences)
        if len(self.failures) < MAX_RECORDED_FAILURES:
            self.failures.append({"kind": kind, **context, "differences": differences})


def run_singles(summary: Summary, engine: ReferencePyFsrsEngine, rust: RustFsrsEngine) -> None:
    at = START_UTC
    for case in single_cases():
        card = build_card(case, at)
        rating = Rating(case.rating)
        expected = engine.review(
            card, rating, at, case.elapsed_engine_days, case.elapsed_engine_days,
            case.config, fuzzing=False,
        )
        actual = rust.review(
            card, rating, at, case.elapsed_engine_days, case.elapsed_engine_days,
            case.config, fuzzing=False,
        )
        summary.singles += 1
        summary.reviews += 1

        differences = compare_outcome(expected, actual)
        if differences:
            summary.record("single", differences, {"case": case.to_json()})

        if case.state != STATE_NEW:
            summary.retrievability_checks += 1
            expected_r = engine.retrievability(card, at, case.elapsed_engine_days, case.config)
            actual_r = rust.retrievability(card, at, case.elapsed_engine_days, case.config)
            if not _same(expected_r, actual_r):
                summary.record(
                    "single",
                    [f"retrievability: reference={expected_r!r} rust={actual_r!r}"],
                    {"case": case.to_json()},
                )


def run_chains(summary: Summary, engine: ReferencePyFsrsEngine, rust: RustFsrsEngine) -> None:
    """Generate legal chains with the reference, then replay them through Rust."""
    rng = random.Random(SEED ^ 0xC4A1_5EED)

    for chain_index in range(CHAINS):
        config = CONFIGS[rng.randrange(len(CONFIGS))]
        length = rng.randint(5, MAX_CHAIN_LENGTH)
        at = CHAIN_ORIGIN + timedelta(days=rng.randrange(0, 900), minutes=rng.randrange(0, 1440))

        state: int = STATE_NEW
        step: int | None = 0
        stability: float | None = None
        difficulty: float | None = None

        for review_index in range(length):
            rating_value = rng.choices(RATINGS, weights=CHAIN_RATING_WEIGHTS, k=1)[0]
            elapsed = 0 if review_index == 0 else rng.choice(CHAIN_ELAPSED)
            case = Case(
                config=config,
                state=state,
                step=step,
                stability=stability,
                difficulty=difficulty,
                rating=rating_value,
                elapsed_engine_days=elapsed,
            )
            card = build_card(case, at)
            rating = Rating(rating_value)
            expected = engine.review(card, rating, at, elapsed, elapsed, config, fuzzing=False)
            replay = rust.review(card, rating, at, elapsed, elapsed, config, fuzzing=False)
            summary.reviews += 1

            differences = compare_outcome(expected, replay)
            if differences:
                summary.record(
                    "chain",
                    differences,
                    {
                        "chain": chain_index,
                        "step": review_index,
                        "case": case.to_json(),
                    },
                )

            state = int(expected.state_after)
            step = expected.step_after
            stability = expected.stability_after
            difficulty = expected.difficulty_after
            at = at + timedelta(days=elapsed)

        summary.chains += 1


def run_differential() -> Summary:
    summary = Summary()
    engine = ReferencePyFsrsEngine()
    rust = RustFsrsEngine()
    run_singles(summary, engine, rust)
    run_chains(summary, engine, rust)
    return summary


def _summary_payload(summary: Summary) -> dict[str, Any]:
    return {
        "seed": SEED,
        "singles": summary.singles,
        "chains": summary.chains,
        "reviews": summary.reviews,
        "retrievability_checks": summary.retrievability_checks,
        "mismatches": summary.mismatches,
        "random_fraction": RANDOM_FRACTION,
        "grid_total": grid_total(),
    }


def main() -> int:
    summary = run_differential()
    payload = _summary_payload(summary)
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")
    print(json.dumps(payload, sort_keys=True))
    if summary.failures:
        FAILURES_PATH.write_text(
            json.dumps(summary.failures, indent=2, sort_keys=True) + "\n", "utf-8"
        )
        for failure in summary.failures:
            print(json.dumps(failure, sort_keys=True))
        return 1
    return 0


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #


def test_the_independent_corpus_is_large_enough() -> None:
    """A2/A3 sizing, checked without paying for the replay."""
    assert SINGLE_CASES >= 250_000, SINGLE_CASES
    assert CHAINS >= 5_000, CHAINS
    assert MAX_CHAIN_LENGTH <= 30
    assert grid_total() >= SINGLE_CASES


def test_the_comparator_detects_perturbations() -> None:
    """A comparator that always returned ``[]`` would make "0 mismatches" empty.

    This pins the oracle itself: one ulp of stability, one extra day of interval,
    a step where there should be ``None``, and one microsecond of due time must
    each be reported.
    """
    case = Case(
        config=CONFIGS[0],
        state=STATE_REVIEW,
        step=None,
        stability=10.0,
        difficulty=5.0,
        rating=3,
        elapsed_engine_days=7,
    )
    card = build_card(case, START_UTC)
    expected = ReferencePyFsrsEngine().review(
        card, Rating(3), START_UTC, 7, 7, case.config, fuzzing=False
    )
    actual = RustFsrsEngine().review(
        card, Rating(3), START_UTC, 7, 7, case.config, fuzzing=False
    )
    assert compare_outcome(expected, actual) == []

    one_ulp = replace(
        actual, stability_after=math.nextafter(actual.stability_after, math.inf)
    )
    assert any(
        difference.startswith("stability_after:")
        for difference in compare_outcome(expected, one_ulp)
    )

    assert any(
        difference.startswith("interval_days:")
        for difference in compare_outcome(
            expected, replace(actual, interval_days=actual.interval_days + 1)
        )
    )
    assert any(
        difference.startswith("step_after:")
        for difference in compare_outcome(expected, replace(actual, step_after=0))
    )
    assert any(
        difference.startswith("due_raw:")
        for difference in compare_outcome(
            expected, replace(actual, due_raw=actual.due_raw + timedelta(microseconds=1))
        )
    )


def test_independent_seed_differential_has_zero_mismatches() -> None:
    """A2 + A3, second seed: every field of every review must agree exactly."""
    summary = run_differential()

    assert summary.singles == SINGLE_CASES, summary.singles
    assert summary.chains == CHAINS, summary.chains
    assert summary.reviews >= summary.singles + summary.chains, summary.reviews
    assert summary.retrievability_checks > 0

    payload = _summary_payload(summary)
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")

    if summary.mismatches:
        FAILURES_PATH.write_text(
            json.dumps(summary.failures, indent=2, sort_keys=True) + "\n", "utf-8"
        )
        fields: dict[str, int] = {}
        for failure in summary.failures:
            for difference in failure["differences"]:
                name = difference.split(":", 1)[0]
                fields[name] = fields.get(name, 0) + 1
        pytest.fail(
            f"{summary.mismatches} mismatched fields over {summary.reviews} reviews "
            f"({summary.singles} singles, {summary.chains} chains); "
            f"by field (first {len(summary.failures)} failures): {fields}\n"
            f"first failure: {json.dumps(summary.failures[0], sort_keys=True)}\n"
            f"failures written to {FAILURES_PATH}",
            pytrace=False,
        )

    print(
        "[independent differential] "
        f"seed={SEED} singles={summary.singles} chains={summary.chains} "
        f"reviews={summary.reviews} retrievability_checks={summary.retrievability_checks} "
        f"mismatches={summary.mismatches}"
    )


if __name__ == "__main__":
    raise SystemExit(main())
