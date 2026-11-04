"""Adversarial optimizer cases, Phase 6 (S6).

The parity suite in ``test_optimizer_parity.py`` uses four realistic corpora.
These are the cases an independent verifier writes around the edges: the exact
400-review floor, one review below it, a corpus with no long-term gap at all, a
single card with 5,000 reviews, a single rating, the extreme ``delta_t`` values,
and duplicated ``(card_id, review_time)`` pairs whose order is only decided by
the log id.

Every fit is compared with ``fsrs-rs-python 0.9.3`` as **bit-identical f32**
(``struct.pack('<f', x)``), and every item list is compared review by review
against an independent implementation of the cumulative-snapshot rule.

Nothing here tolerates a difference: a one-ulp f32 deviation is a failure.
"""

from __future__ import annotations

import random
import re
import struct
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fsrs_rs_python import FSRS, FSRSItem, FSRSReview

from fsrs_core import _native
from fsrs_core.adapters.fsrs.optimizer import (
    MIN_OPTIMIZATION_REVIEWS,
    RustOptimizer,
    build_sequences,
)
from fsrs_core.domain import ReviewLog
from fsrs_core.domain.overrides import RetentionSource
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import InsufficientReviewHistory
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_day import StudyDay

START = datetime(2024, 1, 1, 9, 0, tzinfo=UTC)
USER = UserId(UUID(int=0))
PRESET = PresetId(UUID(int=0))
EXPECTED_PARAMETER_COUNT = 21

#: Realistic-ish rating mix for the large corpora.
RATING_WEIGHTS = ((1, 0.10), (2, 0.15), (3, 0.60), (4, 0.15))
POSITIVE_GAPS = (1, 1, 1, 2, 2, 3, 3, 4, 5, 7, 7, 10, 14, 21, 30, 45, 60)

#: ``FSRSReview`` exposes no getters in 0.9.3; the Debug rendering is the only
#: readable form. The field order is fixed by the struct declaration.
_REVIEW_REPR = re.compile(r"rating: (\d+), delta_t: (\d+)")


# --------------------------------------------------------------------------- #
# Review logs
# --------------------------------------------------------------------------- #


def review_log(
    *,
    log_id: int,
    card_index: int,
    rating: int,
    at: datetime,
    gap: int,
) -> ReviewLog:
    """A complete, valid :class:`ReviewLog`; only the fit-relevant fields vary."""
    return ReviewLog(
        id=ReviewLogId(UUID(int=log_id)),
        user_id=USER,
        card_id=CardId(UUID(int=card_index + 1)),
        preset_id=PRESET,
        preset_version=1,
        sequence=log_id,
        parameters_hash="adversarial",
        rating=Rating(rating),
        review_time=at,
        study_day=StudyDay(at.date()),
        timezone="UTC",
        day_start_hour=4,
        utc_offset_minutes=0,
        elapsed_study_days=gap,
        elapsed_engine_days=gap,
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
        scheduled_interval_days=max(gap, 1),
        scheduled_interval_seconds=max(gap, 1) * 86_400,
        duration_ms=None,
        created_at=at,
    )


def corpus(
    *,
    log_count: int,
    card_count: int,
    seed: int,
    rating: int | None = None,
    gaps: tuple[int, ...] = POSITIVE_GAPS,
    same_day_fraction: float = 0.35,
) -> list[ReviewLog]:
    """A deterministic, deliberately shuffled history.

    ``rating`` forces every review to one grade; ``gaps`` replaces the positive
    gap pool (``(36500,)`` and similar extremes are used by the tests below).
    """
    rng = random.Random(seed)
    logs: list[ReviewLog] = []

    def pick_rating() -> int:
        if rating is not None:
            return rating
        draw = rng.random()
        cumulative = 0.0
        for value, weight in RATING_WEIGHTS:
            cumulative += weight
            if draw < cumulative:
                return value
        return 4

    per_card = [1] * card_count
    for _ in range(log_count - card_count):
        per_card[rng.randrange(card_count)] += 1

    log_id = 0
    for card_index, count in enumerate(per_card):
        stamp = START + timedelta(days=rng.randrange(0, 400), minutes=rng.randrange(0, 720))
        for position in range(count):
            gap = 0 if position == 0 else (0 if rng.random() < same_day_fraction else rng.choice(gaps))
            stamp = stamp + timedelta(days=gap)
            logs.append(
                review_log(
                    log_id=log_id,
                    card_index=card_index,
                    rating=pick_rating(),
                    at=stamp,
                    gap=gap,
                )
            )
            log_id += 1

    rng.shuffle(logs)
    return logs


# --------------------------------------------------------------------------- #
# Reference implementation (independent of the adapter)
# --------------------------------------------------------------------------- #


def sequences(logs: list[ReviewLog]) -> list[list[tuple[int, int]]]:
    """The adapter's grouping, used as the input to the native module."""
    return build_sequences(logs)


def reference_items(logs: list[ReviewLog]) -> list[FSRSItem]:
    """``build_fsrs_items``, written again here from the rule, not imported."""
    by_card: dict[object, list[ReviewLog]] = defaultdict(list)
    for log in logs:
        by_card[log.card_id].append(log)

    items: list[FSRSItem] = []
    for card_logs in by_card.values():
        card_logs.sort(key=lambda log: (log.review_time, log.id))
        reviews: list[FSRSReview] = []
        for log in card_logs:
            reviews.append(FSRSReview(rating=int(log.rating), delta_t=log.elapsed_study_days))
            if log.elapsed_study_days > 0:
                items.append(FSRSItem(reviews=list(reviews)))
    return [item for item in items if item.long_term_review_cnt() > 0]


def reference_fit(logs: list[ReviewLog]) -> list[float]:
    items = reference_items(logs)
    assert items, "the reference corpus must produce at least one item"
    fitted = FSRS(parameters=list(DEFAULT_FSRS6_PARAMETERS)).compute_parameters(items)
    return [float(value) for value in fitted]


def f32(value: float) -> bytes:
    return struct.pack("<f", value)


def assert_fit_is_bit_identical(logs: list[ReviewLog], context: str) -> list[float]:
    expected = reference_fit(logs)
    actual = _native.compute_parameters(sequences(logs))

    assert len(actual) == EXPECTED_PARAMETER_COUNT, context
    mismatched = [
        index
        for index, (left, right) in enumerate(zip(actual, expected, strict=True))
        if f32(left) != f32(right)
    ]
    assert not mismatched, (
        f"{context}: f32 parameters {mismatched} differ; "
        f"native={actual!r} reference={expected!r}"
    )
    return actual


def reference_reviews(item: FSRSItem) -> list[tuple[int, int]]:
    pairs = [(int(rating), int(delta)) for rating, delta in _REVIEW_REPR.findall(repr(item))]
    assert len(pairs) == len(item.reviews), f"could not read {item!r}"
    return pairs


def assert_items_match(logs: list[ReviewLog], context: str) -> list[list[tuple[int, int]]]:
    expected = reference_items(logs)
    actual = _native.build_items(sequences(logs))

    assert len(actual) == len(expected), (
        f"{context}: {len(actual)} items from Rust, {len(expected)} from the reference"
    )
    for index, (native, reference) in enumerate(zip(actual, expected, strict=True)):
        assert native == reference_reviews(reference), f"{context}: item {index} differs"

    expected_distribution = Counter(item.long_term_review_cnt() for item in expected)
    actual_distribution = Counter(sum(1 for _, gap in item if gap > 0) for item in actual)
    assert actual_distribution == expected_distribution, f"{context}: review-count distribution"
    return actual


# --------------------------------------------------------------------------- #
# 1 + 2. The 400-review floor
# --------------------------------------------------------------------------- #


def test_exactly_four_hundred_reviews_fits_and_matches_the_reference() -> None:
    logs = corpus(log_count=400, card_count=20, seed=600_400)
    assert len(logs) == MIN_OPTIMIZATION_REVIEWS

    items = assert_items_match(logs, "400x20")
    assert items, "400 reviews must produce at least one training item"

    parameters = assert_fit_is_bit_identical(logs, "400x20")
    assert len(parameters) == EXPECTED_PARAMETER_COUNT
    # ``fsrs 6.6.2`` filters outlier items; on a 400-review corpus the reference
    # can legitimately return DEFAULT_PARAMETERS. Parity means reproducing that
    # exactly, so no assertion here requires the vector to have moved.
    assert _native.compute_parameters(sequences(logs)) == _native.compute_parameters(
        sequences(logs)
    )


def test_three_hundred_and_ninety_nine_reviews_raises_the_adapter_message() -> None:
    logs = corpus(log_count=MIN_OPTIMIZATION_REVIEWS - 1, card_count=16, seed=600_399)
    assert len(logs) == 399

    with pytest.raises(ValueError) as native_error:
        _native.compute_parameters(sequences(logs))
    assert str(native_error.value) == "399 reviews; at least 400 are required"

    optimizer = RustOptimizer()
    with pytest.raises(InsufficientReviewHistory) as adapter_error:
        optimizer.optimize(logs, DEFAULT_FSRS6_PARAMETERS)
    assert str(adapter_error.value) == "399 reviews; at least 400 are required"

    status = optimizer.status(logs, None, None)
    assert status.can_optimize is False
    assert status.recommended is False
    assert status.is_due is False
    assert status.review_count == 399


def test_four_hundred_reviews_of_which_none_span_a_day_raise() -> None:
    logs = [
        review_log(
            log_id=index,
            card_index=index % 4,
            rating=3,
            at=START,
            gap=0,
        )
        for index in range(MIN_OPTIMIZATION_REVIEWS)
    ]
    expected_message = "no reviews span more than one study day, so no long-term fit is possible"

    assert _native.build_items(sequences(logs)) == []

    with pytest.raises(ValueError) as native_error:
        _native.compute_parameters(sequences(logs))
    assert str(native_error.value) == expected_message

    with pytest.raises(InsufficientReviewHistory) as adapter_error:
        RustOptimizer().optimize(logs, DEFAULT_FSRS6_PARAMETERS)
    assert str(adapter_error.value) == expected_message


# --------------------------------------------------------------------------- #
# 3. One card with 5,000 reviews
# --------------------------------------------------------------------------- #


def test_one_card_with_five_thousand_reviews_matches_the_reference() -> None:
    logs = corpus(log_count=5_000, card_count=1, seed=600_500)
    assert len({log.card_id for log in logs}) == 1

    items = assert_items_match(logs, "5000x1")
    assert len(items) > 1_000, f"expected a long nested item list, got {len(items)}"
    # Snapshots are nested prefixes: the last one sees every review of the card.
    assert len(items[-1]) == 5_000
    # One snapshot per positive gap, and the final item contains them all.
    assert sum(1 for _, gap in items[-1] if gap > 0) == len(items)
    assert items[-1] == [
        (int(log.rating), log.elapsed_study_days)
        for log in sorted(logs, key=lambda log: (log.review_time, log.id))
    ]

    assert_fit_is_bit_identical(logs, "5000x1")


# --------------------------------------------------------------------------- #
# 4. One rating only
# --------------------------------------------------------------------------- #


def test_a_corpus_of_only_good_ratings_matches_the_reference() -> None:
    logs = corpus(log_count=1_000, card_count=40, seed=600_003, rating=3)
    assert {int(log.rating) for log in logs} == {3}

    items = assert_items_match(logs, "1000x40 all-Good")
    assert all(rating == 3 for item in items for rating, _ in item)

    assert_fit_is_bit_identical(logs, "1000x40 all-Good")


# --------------------------------------------------------------------------- #
# 5. delta_t = 0 and delta_t = 36500
# --------------------------------------------------------------------------- #


def test_extreme_delta_t_values_match_the_reference() -> None:
    """Every card has one same-day review and one 36,500-day review."""
    logs: list[ReviewLog] = []
    log_id = 0
    for card_index in range(200):
        logs.append(
            review_log(log_id=log_id, card_index=card_index, rating=3, at=START, gap=0)
        )
        log_id += 1
        logs.append(
            review_log(
                log_id=log_id,
                card_index=card_index,
                rating=3,
                at=START + timedelta(days=36_500),
                gap=36_500,
            )
        )
        log_id += 1

    gaps = {log.elapsed_study_days for log in logs}
    assert gaps == {0, 36_500}

    items = assert_items_match(logs, "delta_t extremes")
    assert all(item[-1][1] == 36_500 for item in items), "every snapshot closes on the big gap"
    assert len(items) == 200
    assert all(item[0][1] == 0 for item in items)

    assert_fit_is_bit_identical(logs, "delta_t extremes")


def test_a_zero_gap_alone_emits_no_item() -> None:
    logs = [
        review_log(log_id=0, card_index=0, rating=3, at=START, gap=0),
        review_log(log_id=1, card_index=0, rating=4, at=START, gap=0),
    ]
    assert _native.build_items(sequences(logs)) == []

    logs_with_gap = [*logs, review_log(log_id=2, card_index=0, rating=1, at=START + timedelta(days=5), gap=5)]
    items = _native.build_items(sequences(logs_with_gap))
    assert items == [[(3, 0), (4, 0), (1, 5)]]


# --------------------------------------------------------------------------- #
# 6. Duplicate (card_id, review_time) ordered by log id
# --------------------------------------------------------------------------- #


def test_duplicate_timestamps_are_ordered_by_log_id_not_input_order() -> None:
    """Two reviews at the same instant: only the UUID decides which came first."""
    early = review_log(log_id=5, card_index=0, rating=2, at=START, gap=0)
    late = review_log(log_id=9, card_index=0, rating=4, at=START, gap=0)
    closes = review_log(
        log_id=6, card_index=0, rating=3, at=START + timedelta(days=2), gap=2
    )
    # A higher id at the *same* instant as ``closes`` must sort after it.
    tied = review_log(
        log_id=10, card_index=0, rating=1, at=START + timedelta(days=2), gap=2
    )

    # By (review_time, id): early(5), late(9), closes(6), tied(10).
    expected_sequence = [[(2, 0), (4, 0), (3, 2), (1, 2)]]
    for ordering in (
        [late, tied, closes, early],
        [early, closes, tied, late],
        [tied, early, late, closes],
    ):
        assert sequences(ordering) == expected_sequence, [log.id for log in ordering]

    shuffled = [late, tied, closes, early]
    items = _native.build_items(sequences(shuffled))
    assert items == [
        [(2, 0), (4, 0), (3, 2)],
        [(2, 0), (4, 0), (3, 2), (1, 2)],
    ]
    assert [_reference_reviews_for(item) for item in reference_items(shuffled)] == items

    # A larger corpus with many duplicate instants must still agree end to end.
    logs = corpus(log_count=1_000, card_count=10, seed=600_004, same_day_fraction=0.9)
    duplicates = sum(
        1
        for card_logs in _grouped(logs).values()
        if len({log.review_time for log in card_logs}) < len(card_logs)
    )
    assert duplicates > 0, "the corpus must contain duplicated instants"
    assert_items_match(logs, "duplicates")
    assert_fit_is_bit_identical(logs, "duplicates")


def _grouped(logs: list[ReviewLog]) -> dict[object, list[ReviewLog]]:
    by_card: dict[object, list[ReviewLog]] = defaultdict(list)
    for log in logs:
        by_card[log.card_id].append(log)
    return by_card


def _reference_reviews_for(item: FSRSItem) -> list[tuple[int, int]]:
    return reference_reviews(item)
