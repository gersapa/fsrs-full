"""Scheduler parity against the frozen reference corpus (gate G2, A2 + A3).

The corpus in ``fixtures/scheduler_golden.jsonl`` was produced in Phase 0 by
running every case through ``py-fsrs 6.3.2``. This module replays each case
through ``fsrs_core._native`` and demands **exact** equality:

* ``state_after`` / ``step_after``: ``None`` and ``Some`` are different answers;
* ``stability_after`` / ``difficulty_after`` / ``retrievability``: compared by
  ``struct.pack('<d', x)``, i.e. bit patterns, never a tolerance;
* ``due_raw``: the full microsecond-precision instant;
* ``interval_days`` / ``interval_seconds``: exact integers.

Nothing here is allowed to loosen. If a case disagrees, the failure is written to
``fixtures/scheduler_failures.json`` (first 20) together with a summary grouped by
field and by config dimension, so the cause is visible without a debugger.
"""

from __future__ import annotations

import json
import struct
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import pytest

from fsrs_core import _native
from tests.parity.corpus import (
    CHAIN_COUNT,
    FIXTURES_DIR,
    SINGLE_CASE_TARGET,
    SchedulerCase,
    iter_cases,
    iter_single_cases,
)
from tests.parity.reference_scheduler import run_case

GOLDEN_PATH = FIXTURES_DIR / "scheduler_golden.jsonl"
FAILURES_PATH = FIXTURES_DIR / "scheduler_failures.json"

#: `py-fsrs 6.3.2`'s `DEFAULT_PARAMETERS`, used by the fuzz tests.
DEFAULT_PARAMETERS = (
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796,
    1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
)

MICROS_PER_SECOND = 1_000_000

SECONDS_PER_DAY = 86_400
DAY_MICROS = SECONDS_PER_DAY * MICROS_PER_SECOND

#: How many failing cases to keep for the report.
MAX_RECORDED_FAILURES = 20

#: Domain `State.REVIEW`.
STATE_REVIEW = 2


# --------------------------------------------------------------------------- #
# Comparison helpers
# --------------------------------------------------------------------------- #


def _float_key(value: float) -> bytes:
    """The exact IEEE-754 encoding of ``value``; equality means bit equality."""
    return struct.pack("<d", value)


def _same_float(actual: float, expected: float) -> bool:
    return _float_key(actual) == _float_key(expected)


def _interval_seconds(interval_micros: int) -> int:
    """The adapter's rule: whole seconds, floored, never negative."""
    return max(0, interval_micros // MICROS_PER_SECOND)


def _interval_days(interval_micros: int, state_after: int) -> int:
    """The adapter's rule: whole days only once the card is in Review."""
    if state_after != STATE_REVIEW:
        return 0
    return _interval_seconds(interval_micros) // SECONDS_PER_DAY


@dataclass(slots=True)
class Failure:
    """One disagreeing field on one review."""

    case_id: str
    kind: str
    step_index: int
    field: str
    expected: object
    actual: object
    dimensions: dict[str, object] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "kind": self.kind,
            "step_index": self.step_index,
            "field": self.field,
            "expected": self.expected,
            "actual": self.actual,
            "input": self.dimensions,
        }


def _config_dimensions(case: dict[str, Any], step: list[Any]) -> dict[str, object]:
    """The inputs, reduced to the fields that can plausibly explain a mismatch."""
    config = case["config"]
    return {
        "kind": case["kind"],
        "state_before": step[0],
        "step_before": step[1],
        "stability_before": step[2],
        "difficulty_before": step[3],
        "rating": step[4],
        "elapsed_engine_days": step[5],
        "desired_retention": config["desired_retention"],
        "maximum_interval": config["maximum_interval"],
        "learning_steps": config["learning_steps_seconds"],
        "relearning_steps": config["relearning_steps_seconds"],
        "enable_fuzzing": config["enable_fuzzing"],
    }


def _native_review(step: list[Any], config: dict[str, Any]) -> tuple[int, int | None, float, float, int]:
    """Call the native engine with exactly the corpus inputs."""
    return _native.review(
        step[0],
        step[1],
        step[2],
        step[3],
        step[4],
        step[5],
        config["parameters"],
        config["desired_retention"],
        [seconds * MICROS_PER_SECOND for seconds in config["learning_steps_seconds"]],
        [seconds * MICROS_PER_SECOND for seconds in config["relearning_steps_seconds"]],
        config["maximum_interval"],
        config["enable_fuzzing"],
        None,
    )


def _compare_review(
    *,
    case_id: str,
    kind: str,
    step_index: int,
    step: list[Any],
    config: dict[str, Any],
    at: datetime,
    expected: dict[str, Any],
    dimensions: dict[str, object],
) -> list[Failure]:
    """Replay one review and list every field that differs."""
    failures: list[Failure] = []
    state, step_after, stability, difficulty, interval_micros = _native_review(step, config)

    def check(name: str, actual: object, wanted: object) -> None:
        matches = (
            _same_float(actual, wanted)
            if isinstance(actual, float) and isinstance(wanted, float)
            else actual == wanted
        )
        if not matches:
            failures.append(
                Failure(
                    case_id=case_id,
                    kind=kind,
                    step_index=step_index,
                    field=name,
                    expected=wanted,
                    actual=actual,
                    dimensions=dimensions,
                )
            )

    check("state_after", state, expected["state_after"])
    check("step_after", step_after, expected["step_after"])
    check("stability_after", stability, expected["stability_after"])
    check("difficulty_after", difficulty, expected["difficulty_after"])

    due = at + timedelta(microseconds=interval_micros)
    check("due_raw", due, datetime.fromisoformat(expected["due_raw"]))
    check("interval_seconds", _interval_seconds(interval_micros), expected["interval_seconds"])
    check("interval_days", _interval_days(interval_micros, state), expected["interval_days"])

    return failures


def _compare_retrievability(
    *,
    case_id: str,
    kind: str,
    step_index: int,
    step: list[Any],
    config: dict[str, Any],
    expected: float,
    dimensions: dict[str, object],
) -> list[Failure]:
    actual = _native.retrievability(
        config["parameters"],
        config["desired_retention"],
        step[2],
        step[5],
    )
    if _same_float(actual, expected):
        return []
    return [
        Failure(
            case_id=case_id,
            kind=kind,
            step_index=step_index,
            field="retrievability",
            expected=expected,
            actual=actual,
            dimensions=dimensions,
        )
    ]


def _check_chain_contiguity(
    case: dict[str, Any], expected_outcomes: list[dict[str, Any]]
) -> list[Failure]:
    """Every chain step must start where the previous review ended.

    This validates the *corpus*, not the port: if it ever fails, the chains are no
    longer replayable and the parity numbers mean nothing.
    """
    failures: list[Failure] = []
    steps = case["steps"]
    for index in range(1, len(steps)):
        previous = expected_outcomes[index - 1]
        current = steps[index]
        for offset, name in ((0, "state"), (1, "step"), (2, "stability"), (3, "difficulty")):
            actual = current[offset]
            wanted = previous[
                {
                    "state": "state_after",
                    "step": "step_after",
                    "stability": "stability_after",
                    "difficulty": "difficulty_after",
                }[name]
            ]
            matches = (
                _float_key(actual) == _float_key(wanted)
                if isinstance(actual, float) and isinstance(wanted, float)
                else actual == wanted
            )
            if not matches:
                failures.append(
                    Failure(
                        case_id=case["case_id"],
                        kind=case["kind"],
                        step_index=index,
                        field=f"chain_input_{name}",
                        expected=wanted,
                        actual=actual,
                        dimensions={"kind": case["kind"]},
                    )
                )
    return failures


# --------------------------------------------------------------------------- #
# Corpus run
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class CorpusResult:
    """Aggregate of one pass over the golden fixture."""

    singles: int = 0
    chains: int = 0
    reviews: int = 0
    failures: list[Failure] = field(default_factory=list)

    def summary(self) -> str:
        if not self.failures:
            return (
                f"{self.reviews} reviews over {self.singles} single cases and "
                f"{self.chains} chains: 0 mismatches"
            )
        by_field = Counter(failure.field for failure in self.failures)
        by_kind = Counter(str(failure.dimensions.get("kind")) for failure in self.failures)
        by_state = Counter(
            f"state={failure.dimensions.get('state_before')} "
            f"rating={failure.dimensions.get('rating')}"
            for failure in self.failures
        )
        by_config = Counter(
            f"retention={failure.dimensions.get('desired_retention')} "
            f"max_interval={failure.dimensions.get('maximum_interval')} "
            f"learning={failure.dimensions.get('learning_steps')} "
            f"relearning={failure.dimensions.get('relearning_steps')}"
            for failure in self.failures
        )
        lines = [
            f"{len(self.failures)} mismatched fields over {self.reviews} reviews "
            f"({self.singles} singles, {self.chains} chains)",
            f"by field:   {dict(by_field.most_common())}",
            f"by kind:    {dict(by_kind.most_common())}",
            f"by state:   {dict(by_state.most_common(8))}",
            f"by config:  {dict(by_config.most_common(8))}",
        ]
        for failure in self.failures[:MAX_RECORDED_FAILURES]:
            lines.append(
                f"  {failure.case_id} step {failure.step_index} {failure.field}: "
                f"expected {failure.expected!r} got {failure.actual!r} "
                f"({failure.dimensions})"
            )
        return "\n".join(lines)


def run_corpus(path: Any = GOLDEN_PATH) -> CorpusResult:
    """Replay every record in the golden fixture and collect mismatches."""
    result = CorpusResult()

    with path.open(encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            case = record["case"]
            expected = record["expected"]
            config = case["config"]

            if case["kind"] == "single":
                result.singles += 1
            else:
                result.chains += 1

            if case["kind"] == "chain":
                result.failures.extend(
                    _check_chain_contiguity(case, expected["outcomes"])
                )

            at = datetime.fromisoformat(case["start_utc"])
            outcomes = expected["outcomes"]
            retrievabilities = expected["retrievability"]

            for index, step in enumerate(case["steps"]):
                result.reviews += 1
                dimensions = _config_dimensions(case, step)
                result.failures.extend(
                    _compare_retrievability(
                        case_id=case["case_id"],
                        kind=case["kind"],
                        step_index=index,
                        step=step,
                        config=config,
                        expected=retrievabilities[index],
                        dimensions=dimensions,
                    )
                )
                result.failures.extend(
                    _compare_review(
                        case_id=case["case_id"],
                        kind=case["kind"],
                        step_index=index,
                        step=step,
                        config=config,
                        at=at,
                        expected=outcomes[index],
                        dimensions=dimensions,
                    )
                )
                at += timedelta(days=step[5])

    return result


def _write_failures(result: CorpusResult) -> None:
    FAILURES_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "summary": result.summary().splitlines(),
        "count": len(result.failures),
        "cases": [failure.to_json() for failure in result.failures[:MAX_RECORDED_FAILURES]],
    }
    FAILURES_PATH.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def test_scheduler_parity_on_the_frozen_corpus() -> None:
    """A2 + A3: zero mismatches across every generated review."""
    assert GOLDEN_PATH.exists(), (
        f"missing {GOLDEN_PATH}; regenerate with "
        "`uv run pytest tests/parity/test_scheduler_parity.py --write-golden`"
    )

    result = run_corpus()

    assert result.singles == SINGLE_CASE_TARGET, result.singles
    assert result.chains == CHAIN_COUNT, result.chains
    assert result.reviews > result.singles + result.chains

    if result.failures:
        _write_failures(result)
        pytest.fail(result.summary() + f"\nfailures written to {FAILURES_PATH}", pytrace=False)


# --------------------------------------------------------------------------- #
# Fuzzing
# --------------------------------------------------------------------------- #


def _reference_fuzz_range(interval_days: int, maximum_interval: int) -> tuple[int, int]:
    """``Scheduler._get_fuzz_range`` from ``fsrs 6.3.2``, transcribed verbatim.

    The reference nests it inside ``_get_fuzzed_interval``, so it cannot be
    imported; the transcription is checked against real ``py-fsrs`` output by
    ``test_fuzzed_interval_matches_py_fsrs`` below. The early exit for intervals
    below 2.5 days is the caller's, and is reproduced because ``_native.fuzz_range``
    is exposed as a standalone function.
    """
    if interval_days < 3:
        return interval_days, interval_days
    delta = 1.0
    for start, end, factor in ((2.5, 7.0, 0.15), (7.0, 20.0, 0.10), (20.0, float("inf"), 0.05)):
        delta += factor * max(min(float(interval_days), end) - start, 0.0)
    min_ivl = round(interval_days - delta)
    max_ivl = round(interval_days + delta)
    min_ivl = max(2, min_ivl)
    max_ivl = min(max_ivl, maximum_interval)
    min_ivl = min(min_ivl, max_ivl)
    return min_ivl, max_ivl


@pytest.mark.parametrize("maximum_interval", [30, 365, 36500])
def test_fuzz_range_matches_the_reference(maximum_interval: int) -> None:
    """The range is deterministic, so it must match exactly, for a wide grid."""
    for interval_days in range(0, 2000):
        expected = _reference_fuzz_range(interval_days, maximum_interval)
        assert _native.fuzz_range(interval_days, maximum_interval) == expected, (
            f"interval {interval_days} max {maximum_interval}"
        )


DRAWS = (0.0, 0.001, 0.25, 0.5, 0.75, 0.999, 0.9999, 0.999999, 0.9999999999)

STABILITIES = (0.001, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0, 30.0, 100.0, 1000.0, 10_000.0)


def _native_plain_days(
    stability: float,
    maximum_interval: int,
    *,
    difficulty: float = 5.0,
    rating: int = 3,
    elapsed: int = 10,
) -> int:
    """The unfuzzed interval, in days, for a Review card at ``stability``."""
    _, _, _, _, interval_micros = _native.review(
        2, None, stability, difficulty, rating, elapsed,
        DEFAULT_PARAMETERS, 0.9, [], [], maximum_interval, False, None,
    )
    assert interval_micros % DAY_MICROS == 0
    return interval_micros // DAY_MICROS


@pytest.mark.parametrize("draw", DRAWS)
def test_fuzzed_interval_matches_py_fsrs(
    draw: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end fuzz parity: the same injected draw yields the same interval.

    ``py-fsrs`` samples the module-level ``random`` in ``fsrs.scheduler``, so the
    draw is injected by monkeypatching it there. The Rust side takes ``fuzz_draw``
    verbatim. The unfuzzed interval is taken from the Rust engine, so this compares
    the *fuzz* decision only -- and the unfuzzed interval itself is already covered
    bit-exactly by the corpus.
    """
    import fsrs
    import fsrs.scheduler as fsrs_scheduler

    monkeypatch.setattr(fsrs_scheduler, "random", lambda: draw)

    for stability in STABILITIES:
        for maximum_interval in (30, 365, 36500):
            plain_days = _native_plain_days(stability, maximum_interval)
            scheduler = fsrs.Scheduler(maximum_interval=maximum_interval, enable_fuzzing=True)
            expected = scheduler._get_fuzzed_interval(
                interval=timedelta(days=plain_days)
            ).days

            state, step, _, _, interval_micros = _native.review(
                2, None, stability, 5.0, 3, 10,
                DEFAULT_PARAMETERS, 0.9, [], [], maximum_interval, True, draw,
            )
            assert (state, step) == (2, None)
            assert interval_micros % DAY_MICROS == 0
            assert interval_micros // DAY_MICROS == expected, (
                f"stability {stability} plain {plain_days} max {maximum_interval} draw {draw}"
            )
            assert interval_micros // DAY_MICROS <= maximum_interval


def test_short_intervals_are_never_fuzzed(monkeypatch: pytest.MonkeyPatch) -> None:
    """`py-fsrs` returns the interval untouched below 2.5 days."""
    import fsrs.scheduler as fsrs_scheduler

    monkeypatch.setattr(fsrs_scheduler, "random", lambda: 0.5)

    for plain in range(0, 3):
        assert _native.fuzz_range(plain, 36500) == (plain, plain)

    # A card that provably lands on a one-day interval: remember it and every
    # draw leaves the interval alone.
    plain_days = _native_plain_days(0.001, 36500, difficulty=10.0, rating=1, elapsed=30)
    assert plain_days == 1
    for draw in DRAWS:
        _, _, _, _, interval_micros = _native.review(
            2, None, 0.001, 10.0, 1, 30,
            DEFAULT_PARAMETERS, 0.9, [], [], 36500, True, draw,
        )
        assert interval_micros == DAY_MICROS


def test_fuzzing_is_ignored_outside_review_state() -> None:
    """A learning step keeps its exact minute-level interval even with fuzzing on."""
    one_minute = 60 * MICROS_PER_SECOND
    ten_minutes = 600 * MICROS_PER_SECOND
    steps = [one_minute, ten_minutes]

    for rating, expected in (
        (1, one_minute),  # back to step 0
        (2, 330 * MICROS_PER_SECOND),  # (1min + 10min) / 2
        (3, ten_minutes),  # advances to step 1
    ):
        _, _, _, _, interval_micros = _native.review(
            0, 0, None, None, rating, 0,
            DEFAULT_PARAMETERS, 0.9, steps, [ten_minutes], 36500, True, 0.5,
        )
        assert interval_micros == expected, f"rating {rating}"

    # Easy graduates, so it *is* fuzzed -- but the interval is still whole days.
    state, step, _, _, easy_micros = _native.review(
        0, 0, None, None, 4, 0,
        DEFAULT_PARAMETERS, 0.9, steps, [ten_minutes], 36500, True, 0.5,
    )
    assert (state, step) == (STATE_REVIEW, None)
    assert easy_micros % DAY_MICROS == 0


# --------------------------------------------------------------------------- #
# Corpus maintenance
# --------------------------------------------------------------------------- #


@pytest.mark.slow
def test_write_golden(pytestconfig: pytest.Config) -> None:
    """Freeze ``{"case": ..., "expected": ...}`` records for later parity runs."""
    if not pytestconfig.getoption("write_golden"):
        pytest.skip("pass --write-golden to regenerate the parity fixture")

    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    single = 0
    chains = 0
    steps = 0

    with GOLDEN_PATH.open("w", encoding="utf-8", newline="\n") as handle:
        for case in iter_cases():
            expected = run_case(case)
            handle.write(
                json.dumps(
                    {"case": case.to_json(), "expected": expected},
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            handle.write("\n")
            steps += len(case.steps)
            if case.kind == "single":
                single += 1
            else:
                chains += 1

    assert single == SINGLE_CASE_TARGET
    assert chains == CHAIN_COUNT
    assert single + chains == SINGLE_CASE_TARGET + CHAIN_COUNT
    assert steps > single + chains
    assert GOLDEN_PATH.stat().st_size > 0


def test_golden_case_round_trips() -> None:
    """``SchedulerCase.to_json`` / ``from_json`` must be lossless."""
    sample = next(iter_single_cases(1))
    restored = SchedulerCase.from_json(json.loads(json.dumps(sample.to_json())))
    assert restored.to_json() == sample.to_json()
