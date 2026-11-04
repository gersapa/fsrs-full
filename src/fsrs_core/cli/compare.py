"""``fsrs-full compare``: differential run against the Python references.

Two independent comparisons, both exact:

* **scheduler** -- rebuild one review chain per card from the export (a card
  starts at ``NEW``; each log supplies its rating and elapsed study days) and run
  every step through ``py-fsrs 6.3.2`` (:class:`ReferencePyFsrsEngine`) and
  through the Rust engine. Every field of every outcome must have the same value,
  with floats compared by IEEE-754 bit pattern.
* **optimizer** -- fit the same history with ``fsrs-rs-python 0.9.3`` and with
  :class:`fsrs_core.adapters.fsrs.optimizer.RustOptimizer`; the 21 ``f32`` weights
  must be bit-identical.

This module is imported **only** by ``fsrs-full compare``. It reaches for the two
dev-only packages, so the other commands never pay for them, and it is not
importable on a production install -- which is exactly why the CLI loads it
lazily.

It is a development tool, not an acceptance gate: the frozen corpus in
``tests/parity/`` is the gate. ``compare`` exists so a maintainer can re-run the
same idea against a *real* export.
"""

from __future__ import annotations

import struct
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

from fsrs_rs_python import FSRS, FSRSItem, FSRSReview

from fsrs_core.adapters.fsrs.engine import RustFsrsEngine
from fsrs_core.adapters.fsrs.optimizer import RustOptimizer, build_sequences
from fsrs_core.adapters.fsrs.reference_engine import ReferencePyFsrsEngine
from fsrs_core.cli._exit import EXIT_MISMATCH, EXIT_OK
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.domain.dto import ReviewOutcome
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.ids import CardId, PresetId, UserId

_MAX_REPORTED_MISMATCHES: Final = 5
_MIN_OPTIMIZATION_REVIEWS: Final = 400


def _bits(value: float) -> bytes:
    return struct.pack("<d", value)


def _groups(logs: Sequence[ReviewLog]) -> list[list[ReviewLog]]:
    """Per-card chains, in first-seen card order, ordered as the adapter orders."""
    by_card: dict[CardId, list[ReviewLog]] = defaultdict(list)
    for log in logs:
        by_card[log.card_id].append(log)
    groups = []
    for card_logs in by_card.values():
        card_logs.sort(key=lambda log: (log.review_time, log.id))
        groups.append(card_logs)
    return groups


def _card(
    log: ReviewLog,
    state: State,
    step: int | None,
    stability: float | None,
    difficulty: float | None,
) -> Card:
    """The card *before* ``log``, reconstructed from the chain's running state."""
    at = log.review_time
    elapsed = log.elapsed_study_days
    last_review = None
    if state is not State.NEW:
        last_review = (
            at - timedelta(days=elapsed) if elapsed >= 1 else at - timedelta(hours=1)
        )
    return Card(
        id=CardId(log.card_id),
        user_id=UserId(log.user_id),
        preset_id=PresetId(log.preset_id),
        state=state,
        step=step,
        stability=stability,
        difficulty=difficulty,
        due=at,
        last_review=last_review,
        created_at=last_review or at,
        updated_at=at,
        reps=0 if state is State.NEW else 1,
    )


def _outcome(outcome: ReviewOutcome) -> tuple[object, ...]:
    return (
        int(outcome.state_after),
        outcome.step_after,
        outcome.stability_after,
        outcome.difficulty_after,
        outcome.interval_days,
        outcome.interval_seconds,
        outcome.due_raw,
    )


def _same(left: tuple[object, ...], right: tuple[object, ...]) -> bool:
    for wanted, got in zip(left, right, strict=True):
        if isinstance(wanted, float) and isinstance(got, float):
            if _bits(wanted) != _bits(got):
                return False
        elif wanted != got:
            return False
    return True


def _describe(outcome: tuple[object, ...]) -> str:
    return (
        f"state_after={outcome[0]}, step_after={outcome[1]!r}, "
        f"stability_after={outcome[2]!r}, difficulty_after={outcome[3]!r}, "
        f"interval_days={outcome[4]}, interval_seconds={outcome[5]}, "
        f"due_raw={outcome[6]}"
    )


def _compare_scheduler(logs: Sequence[ReviewLog]) -> tuple[int, int, int, list[str]]:
    """``(cards, reviews, mismatches, examples)`` for the scheduler path."""
    config = SchedulerConfig(enable_fuzzing=False)
    reference = ReferencePyFsrsEngine()
    native = RustFsrsEngine()

    groups = _groups(logs)
    reviews = 0
    mismatches = 0
    examples: list[str] = []

    for card_logs in groups:
        state = State.NEW
        step: int | None = 0
        stability: float | None = None
        difficulty: float | None = None

        for log in card_logs:
            card = _card(log, state, step, stability, difficulty)
            reviewed_at: datetime = log.review_time
            elapsed = log.elapsed_study_days
            wanted = reference.review(
                card, Rating(log.rating), reviewed_at, elapsed, elapsed, config, fuzzing=False
            )
            got = native.review(
                card, Rating(log.rating), reviewed_at, elapsed, elapsed, config, fuzzing=False
            )

            reviews += 1
            if not _same(_outcome(wanted), _outcome(got)):
                mismatches += 1
                if len(examples) < _MAX_REPORTED_MISMATCHES:
                    examples.append(
                        f"card {log.card_id} at {reviewed_at.isoformat()}: "
                        f"expected [{_describe(_outcome(wanted))}], "
                        f"got [{_describe(_outcome(got))}]"
                    )

            # The chain continues from the *reference* state, so one early
            # mismatch cannot cascade into every later review of the card.
            state = wanted.state_after
            step = wanted.step_after
            stability = wanted.stability_after
            difficulty = wanted.difficulty_after

    return len(groups), reviews, mismatches, examples


def _reference_items(sequences: Sequence[Sequence[tuple[int, int]]]) -> list[FSRSItem]:
    """The consumer app's ``build_fsrs_items``, copied verbatim."""
    items: list[FSRSItem] = []
    for sequence in sequences:
        reviews: list[FSRSReview] = []
        for rating, delta_t in sequence:
            reviews.append(FSRSReview(rating=int(rating), delta_t=int(delta_t)))
            if delta_t > 0:
                items.append(FSRSItem(reviews=list(reviews)))
    return [item for item in items if item.long_term_review_cnt() > 0]


def run(logs: Sequence[ReviewLog], current_parameters: Sequence[float]) -> int:
    """Run both comparisons; ``0`` when everything agrees, ``4`` otherwise."""
    cards, reviews, mismatches, examples = _compare_scheduler(logs)
    print(f"scheduler: {cards} cards, {reviews} reviews, {mismatches} mismatches")
    for example in examples:
        print(f"  {example}")

    optimizer_ok = True
    if len(logs) < _MIN_OPTIMIZATION_REVIEWS:
        print(f"optimizer: skipped ({len(logs)} reviews; at least 400 are required)")
    else:
        items = _reference_items(build_sequences(logs))
        if not items:
            print("optimizer: skipped (no review spans more than one study day)")
        else:
            reference_parameters = FSRS(
                parameters=list(current_parameters)
            ).compute_parameters(items)
            native_parameters = RustOptimizer().optimize(logs, current_parameters).parameters

            identical = len(reference_parameters) == len(native_parameters) and all(
                struct.pack("<f", float(wanted)) == struct.pack("<f", float(got))
                for wanted, got in zip(reference_parameters, native_parameters, strict=True)
            )
            optimizer_ok = identical
            width = (
                max(
                    abs(float(wanted) - float(got))
                    for wanted, got in zip(
                        reference_parameters, native_parameters, strict=True
                    )
                )
                if len(reference_parameters) == len(native_parameters)
                else float("inf")
            )
            print(
                f"optimizer: {len(logs)} reviews, {len(items)} items, "
                f"{len(reference_parameters)} parameters, "
                f"max |delta| = {width!r}, "
                f"bit-identical: {'true' if identical else 'false'}"
            )
            if not identical:
                print(
                    "  reference: "
                    + ", ".join(f"{value!r}" for value in reference_parameters)
                )
                print(
                    "  native:    "
                    + ", ".join(f"{value!r}" for value in native_parameters)
                )

    passed = mismatches == 0 and optimizer_ok
    print(f"compare: {'PASS' if passed else 'FAILED'}")
    return EXIT_OK if passed else EXIT_MISMATCH


__all__ = ["run"]
