"""Wiring tests for the Rust optimizer adapter and the optimization service.

These cover the Phase 4 seam rather than the maths: grouping and ordering of review
logs, the reference adapter's three error messages, and the one-to-one mapping from
the native status dict to :class:`OptimizationStatus`. The fit itself is verified
bit-for-bit in ``tests/parity/test_optimizer_parity.py``; here the corpora are small
so the suite stays fast.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from fsrs_core import _native
from fsrs_core.adapters.fsrs.optimizer import (
    MIN_OPTIMIZATION_REVIEWS,
    RustOptimizer,
    build_sequences,
)
from fsrs_core.application import OptimizerService
from fsrs_core.domain import (
    OptimizationFit,
    OptimizationOutcome,
    OptimizationStatus,
    ReviewLog,
)
from fsrs_core.domain.overrides import RetentionSource
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import InsufficientReviewHistory, ValidationError
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_day import StudyDay

NOW = datetime(2026, 1, 1, tzinfo=UTC)
USER = UserId(UUID(int=0))
PRESET = PresetId(UUID(int=0))

#: ``[(rating, elapsed_study_days), ...]`` per card, the reference test's corpus.
REFERENCE_PATTERN = ((3, 0), (3, 1), (3, 3), (2, 7), (3, 15), (4, 30))


def card_id(index: int) -> CardId:
    return CardId(UUID(int=index + 1))


def log(
    card_index: int,
    sequence: int,
    *,
    at: datetime,
    elapsed: int,
    rating: Rating = Rating.GOOD,
) -> ReviewLog:
    """A complete :class:`ReviewLog`, deterministic in every field."""
    return ReviewLog(
        id=ReviewLogId(UUID(int=card_index * 100_000 + sequence + 1)),
        user_id=USER,
        card_id=card_id(card_index),
        preset_id=PRESET,
        preset_version=1,
        sequence=sequence,
        parameters_hash="test",
        rating=rating,
        review_time=at,
        study_day=StudyDay(at.date()),
        timezone="UTC",
        day_start_hour=4,
        utc_offset_minutes=0,
        elapsed_study_days=elapsed,
        elapsed_engine_days=elapsed,
        effective_desired_retention=0.9,
        retention_source=RetentionSource.PRESET,
        state_before=State.REVIEW,
        step_before=None,
        stability_before=10.0,
        difficulty_before=5.0,
        state_after=State.REVIEW,
        step_after=None,
        stability_after=20.0,
        difficulty_after=5.0,
        scheduled_interval_days=10,
        scheduled_interval_seconds=864_000,
        duration_ms=None,
        created_at=at,
    )


def realistic_logs(cards: int = 200) -> list[ReviewLog]:
    logs: list[ReviewLog] = []
    for index in range(cards):
        for step, (rating, gap) in enumerate(REFERENCE_PATTERN):
            logs.append(
                log(
                    index,
                    step,
                    at=NOW + timedelta(days=index * 40 + step),
                    elapsed=gap,
                    rating=Rating(rating),
                )
            )
    return logs


# --------------------------------------------------------------------------- #
# Sequence construction
# --------------------------------------------------------------------------- #


def test_sequences_are_grouped_by_card_and_sorted_by_time_then_id() -> None:
    first = log(0, 1, at=NOW + timedelta(days=5), elapsed=5, rating=Rating.EASY)
    second = log(0, 2, at=NOW + timedelta(days=1), elapsed=1, rating=Rating.AGAIN)
    # Same instant as ``first`` but a higher log id, so the id breaks the tie.
    tie = log(0, 3, at=first.review_time, elapsed=0, rating=Rating.HARD)

    # Deliberately unsorted input: a stable sort by time alone would keep ``tie``
    # before ``first``.
    sequences = build_sequences([tie, second, first])

    assert sequences == [[(1, 1), (4, 5), (2, 0)]]


def test_sequences_keep_one_entry_per_card_in_first_seen_order() -> None:
    logs = [
        log(1, 0, at=NOW, elapsed=0),
        log(0, 0, at=NOW, elapsed=0),
        log(1, 1, at=NOW + timedelta(days=2), elapsed=2),
    ]

    sequences = build_sequences(logs)

    assert [len(sequence) for sequence in sequences] == [2, 1]


# --------------------------------------------------------------------------- #
# The fit
# --------------------------------------------------------------------------- #


def test_fit_reports_counts_and_a_finite_vector() -> None:
    logs = realistic_logs()

    fit = RustOptimizer().optimize(logs, ())

    assert isinstance(fit, OptimizationFit)
    assert len(fit.parameters) == 21
    assert all(math.isfinite(value) for value in fit.parameters)
    assert fit.review_count == len(logs) == 1_200
    assert fit.card_count == 200
    assert 0 <= fit.duration_ms < 60_000


def test_too_few_reviews_raise_the_reference_message() -> None:
    logs = [log(0, index, at=NOW + timedelta(days=index), elapsed=1) for index in range(10)]

    with pytest.raises(InsufficientReviewHistory) as error:
        RustOptimizer().optimize(logs, ())

    assert str(error.value) == "10 reviews; at least 400 are required"


def test_a_history_without_a_positive_gap_raises_the_reference_message() -> None:
    logs = [
        log(card, index, at=NOW + timedelta(minutes=index), elapsed=0)
        for card in range(4)
        for index in range(MIN_OPTIMIZATION_REVIEWS // 4)
    ]

    with pytest.raises(InsufficientReviewHistory) as error:
        RustOptimizer().optimize(logs, ())

    assert (
        str(error.value)
        == "no reviews span more than one study day, so no long-term fit is possible"
    )


def test_current_parameters_do_not_influence_the_fit() -> None:
    """``fsrs 6.6.2`` always starts from scratch; the argument is not a seed."""
    logs = realistic_logs(cards=80)

    empty = RustOptimizer().optimize(logs, ())
    seeded = RustOptimizer().optimize(logs, (0.5,) * 21)

    assert seeded.parameters == empty.parameters


def test_a_fit_that_is_not_twenty_one_values_long_is_rejected() -> None:
    with pytest.raises(ValidationError):
        OptimizationFit(parameters=(1.0,), review_count=1, card_count=1, duration_ms=0)


# --------------------------------------------------------------------------- #
# Status and the service
# --------------------------------------------------------------------------- #


def test_status_maps_the_native_policy_one_to_one() -> None:
    logs = realistic_logs(cards=10)

    status = RustOptimizer().status(logs, 400, 30)
    native = _native.optimization_status(len(logs), 10, 400, 30)

    assert isinstance(status, OptimizationStatus)
    assert status.review_count == native["review_count"]
    assert status.card_count == native["card_count"]
    assert status.can_optimize is native["can_optimize"]
    assert status.recommended is native["recommended"]
    assert status.is_due is native["is_due"]
    assert status.reviews_since_last == native["reviews_since_last"]
    assert status.next_due_at_review_count == native["next_due_at_review_count"]


def test_service_fits_and_evaluates_without_lasting_state() -> None:
    logs = realistic_logs()
    service = OptimizerService(RustOptimizer())

    outcome = service.optimize(logs, (0.4,) * 21, last_optimized_at_review_count=400, days_since_last=31)

    assert isinstance(outcome, OptimizationOutcome)
    assert outcome.previous_parameters == (0.4,) * 21
    assert outcome.status.can_optimize is True
    assert outcome.status.is_due is True
    assert outcome.fit.review_count == 1_200
    # Two calls see exactly the same history: the service stored nothing.
    assert service.fit(logs, ()).parameters == outcome.fit.parameters
