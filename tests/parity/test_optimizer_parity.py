"""Optimizer parity against ``fsrs-rs-python 0.9.3`` (gate G3, criterion A4).

Two things are compared, and neither may be loosened:

* **Item construction** -- the cumulative-snapshot rule. The native module returns
  the snapshots as plain ``[(rating, delta_t), ...]`` lists, so the shape can be
  compared item by item against the reference, including
  ``long_term_review_cnt()``.
* **The fit** -- the 21 parameters must be *bit identical*. The comparison packs
  each value with ``struct.pack('<f', value)``, i.e. it compares the ``f32`` bit
  patterns the ``fsrs`` crate produced. ``pytest.approx`` and any epsilon are
  forbidden here: a one-ulp difference means the port is wrong, not "close".

The reference path is the app adapter copied verbatim (``_reference_build_items``
and ``_reference_optimize``), calling
``fsrs_rs_python.FSRS(parameters=...).compute_parameters(items)``.

Timings per corpus are appended to ``fixtures/optimizer_parity_report.json`` so
Phase 6 has a baseline; that file is generated, not a frozen fixture.
"""

from __future__ import annotations

import json
import math
import random
import re
import struct
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fsrs_rs_python import FSRS, FSRSItem, FSRSReview

from fsrs_core import _native
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS

START = datetime(2024, 1, 1, tzinfo=UTC)

#: Deliberate same-day cluster: this fraction of steps closes no study day at all,
#: so ``delta_t = 0`` reviews are well represented in every corpus.
SAME_DAY_FRACTION = 0.35

#: Realistic rating skew: Again 10%, Hard 15%, Good 60%, Easy 15%.
RATING_WEIGHTS = ((1, 0.10), (2, 0.15), (3, 0.60), (4, 0.15))

#: Positive gaps, biased towards short intervals like a real collection.
POSITIVE_GAPS = (1, 1, 1, 2, 2, 3, 3, 4, 5, 7, 7, 10, 14, 21, 30, 45, 60)

MIN_OPTIMIZATION_REVIEWS = 400
RECOMMENDED_OPTIMIZATION_REVIEWS = 1_000
OPTIMIZATION_DUE_DAYS = 30
EXPECTED_PARAMETER_COUNT = 21

#: ``fsrs_rs_python.FSRSReview`` exposes no getters in 0.9.3 -- only its ``Debug``
#: rendering -- so the only way to read a reference item back is to parse that
#: rendering. The field order is fixed by the struct declaration.
_REVIEW_REPR = re.compile(r"rating: (\d+), delta_t: (\d+)")

REPORT_PATH = Path(__file__).resolve().parent / "fixtures" / "optimizer_parity_report.json"

#: Corpus sizes: ``(label, logs, cards, seed)``. Distinct seeds per corpus so the
#: four fits are not four views of one generator state.
CORPORA = (
    ("400x20", 400, 20, 20240101),
    ("1000x40", 1_000, 40, 20240202),
    ("5000x200", 5_000, 200, 20240303),
    ("20000x500", 20_000, 500, 20240404),
)


# --------------------------------------------------------------------------- #
# Corpus
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class FakeLog:
    """The five fields the adapter reads off a ``ReviewLog``, and nothing else."""

    id: int
    card_id: int
    rating: int
    review_time: datetime
    elapsed_study_days: int


def _rating(rng: random.Random) -> int:
    draw = rng.random()
    cumulative = 0.0
    for rating, weight in RATING_WEIGHTS:
        cumulative += weight
        if draw < cumulative:
            return rating
    return 4


def _gap(rng: random.Random) -> int:
    if rng.random() < SAME_DAY_FRACTION:
        return 0
    return POSITIVE_GAPS[rng.randrange(len(POSITIVE_GAPS))]


def _review_counts(log_count: int, card_count: int, rng: random.Random) -> list[int]:
    """Spread ``log_count`` reviews over ``card_count`` cards, at least one each.

    A uniform random assignment produces a multinomial spread, so a few cards end
    up with a single review and others with three or four times the mean -- which
    is what ``long_term_review_cnt()`` needs in order to see a range of shapes.
    """
    counts = [1] * card_count
    for _ in range(log_count - card_count):
        counts[rng.randrange(card_count)] += 1
    return counts


def make_corpus(log_count: int, card_count: int, seed: int) -> list[FakeLog]:
    """Build a deterministic, deliberately unsorted review history."""
    rng = random.Random(seed)
    counts = _review_counts(log_count, card_count, rng)

    logs: list[FakeLog] = []
    next_id = 0
    for card_index, count in enumerate(counts):
        stamp = START + timedelta(days=rng.randrange(0, 400))
        for position in range(count):
            # The first review of a card has no gap by definition.
            gap = 0 if position == 0 else _gap(rng)
            stamp = stamp + timedelta(days=gap)
            logs.append(
                FakeLog(
                    id=next_id,
                    card_id=card_index,
                    rating=_rating(rng),
                    review_time=stamp,
                    # A zero gap keeps the same stamp, so consecutive same-day
                    # reviews share a timestamp and are ordered by `id` alone --
                    # exactly the tiebreak the adapter's sort key provides.
                    elapsed_study_days=gap,
                )
            )
            next_id += 1

    rng.shuffle(logs)
    return logs


def _grouped(logs: list[FakeLog]) -> list[list[FakeLog]]:
    """Group by card in first-appearance order and sort by ``(time, id)``."""
    by_card: dict[int, list[FakeLog]] = defaultdict(list)
    for log in logs:
        by_card[log.card_id].append(log)
    for card_logs in by_card.values():
        card_logs.sort(key=lambda log: (log.review_time, log.id))
    return list(by_card.values())


def to_sequences(logs: list[FakeLog]) -> list[list[tuple[int, int]]]:
    """What the Python adapter hands the native module."""
    return [
        [(log.rating, log.elapsed_study_days) for log in card_logs]
        for card_logs in _grouped(logs)
    ]


# --------------------------------------------------------------------------- #
# Reference implementation (copied verbatim from the app adapter)
# --------------------------------------------------------------------------- #


def _reference_build_items(logs: list[FakeLog]) -> list[FSRSItem]:
    """``build_fsrs_items`` from the consumer app, unchanged."""
    by_card: dict[int, list[FakeLog]] = defaultdict(list)
    for log in logs:
        by_card[log.card_id].append(log)

    items: list[FSRSItem] = []
    for card_logs in by_card.values():
        card_logs.sort(key=lambda log: (log.review_time, log.id))
        reviews: list[FSRSReview] = []
        for log in card_logs:
            delta = log.elapsed_study_days
            reviews.append(FSRSReview(rating=int(log.rating), delta_t=delta))
            if delta > 0:
                items.append(FSRSItem(reviews=list(reviews)))
    return [item for item in items if item.long_term_review_cnt() > 0]


class InsufficientReviewHistory(Exception):
    """Local stand-in for the app's exception of the same name."""


def _reference_optimize(
    logs: list[FakeLog],
    current_parameters: list[float] | None = None,
    *,
    enable_short_term: bool = True,
) -> list[float]:
    """``optimize_parameters`` from the consumer app, unchanged."""
    if len(logs) < MIN_OPTIMIZATION_REVIEWS:
        raise InsufficientReviewHistory(
            f"{len(logs)} reviews; at least {MIN_OPTIMIZATION_REVIEWS} are required"
        )
    items = _reference_build_items(logs)
    if not items:
        raise InsufficientReviewHistory(
            "no reviews span more than one study day, so no long-term fit is possible"
        )
    parameters_to_seed_with = (
        list(DEFAULT_FSRS6_PARAMETERS) if current_parameters is None else current_parameters
    )
    optimized = FSRS(parameters=parameters_to_seed_with).compute_parameters(
        items, enable_short_term=enable_short_term
    )
    parameters = [float(value) for value in optimized]
    if len(parameters) != EXPECTED_PARAMETER_COUNT:
        raise InsufficientReviewHistory(
            f"optimizer returned {len(parameters)} parameters, expected 21"
        )
    return parameters


# --------------------------------------------------------------------------- #
# Comparison helpers
# --------------------------------------------------------------------------- #


def _f32_key(value: float) -> bytes:
    """The exact ``f32`` encoding: equality means the same bits."""
    return struct.pack("<f", value)


def _max_abs_diff(left: list[float], right: list[float]) -> float:
    return max((abs(a - b) for a, b in zip(left, right, strict=True)), default=0.0)


def _reference_reviews(item: FSRSItem) -> list[tuple[int, int]]:
    """The ``(rating, delta_t)`` pairs of a reference item, in order.

    The binding offers no attribute access on ``FSRSReview``, so its ``Debug``
    rendering is the readable form. The parsed length is checked against the
    item's own review count so a rendering change cannot silently pass.
    """
    reviews = [(int(rating), int(delta_t)) for rating, delta_t in _REVIEW_REPR.findall(repr(item))]
    assert len(reviews) == len(item.reviews), f"could not read {item!r}"
    return reviews


def _record_timing(label: str, **values: Any) -> None:
    """Append a row to the generated timing report; never fails a test."""
    print(f"[optimizer parity] {label}: {values}")
    try:
        report: dict[str, Any] = (
            json.loads(REPORT_PATH.read_text("utf-8")) if REPORT_PATH.exists() else {}
        )
        report[label] = values
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", "utf-8")
    except OSError:  # pragma: no cover - a read-only checkout must not fail the suite
        pass


# --------------------------------------------------------------------------- #
# Item construction
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("label", "log_count", "card_count", "seed"), CORPORA)
def test_item_construction_matches_reference(
    label: str, log_count: int, card_count: int, seed: int
) -> None:
    logs = make_corpus(log_count, card_count, seed)
    reference_items = _reference_build_items(logs)
    native_items = _native.build_items(to_sequences(logs))

    assert len(native_items) == len(reference_items), (
        f"{label}: {len(native_items)} items from Rust, "
        f"{len(reference_items)} from the reference"
    )

    for index, (native, reference) in enumerate(zip(native_items, reference_items, strict=True)):
        assert native == _reference_reviews(reference), f"{label}: item {index} differs"

    reference_distribution = Counter(item.long_term_review_cnt() for item in reference_items)
    native_distribution = Counter(
        sum(1 for _, delta_t in item if delta_t > 0) for item in native_items
    )
    assert native_distribution == reference_distribution, (
        f"{label}: long_term_review_cnt distribution differs"
    )


def test_item_construction_of_the_reference_docstring_example() -> None:
    """``[(3,0), (4,0), (3,1), (3,3)]`` on one card yields two nested snapshots."""
    logs = [
        FakeLog(id=0, card_id=0, rating=3, review_time=START, elapsed_study_days=0),
        FakeLog(id=1, card_id=0, rating=4, review_time=START, elapsed_study_days=0),
        FakeLog(
            id=2,
            card_id=0,
            rating=3,
            review_time=START + timedelta(days=1),
            elapsed_study_days=1,
        ),
        FakeLog(
            id=3,
            card_id=0,
            rating=3,
            review_time=START + timedelta(days=4),
            elapsed_study_days=3,
        ),
    ]
    native_items = _native.build_items(to_sequences(logs))
    assert len(native_items) == 2
    assert [sum(1 for _, delta_t in item if delta_t > 0) for item in native_items] == [1, 2]
    assert native_items[0] == [(3, 0), (4, 0), (3, 1)]
    assert native_items[1] == [(3, 0), (4, 0), (3, 1), (3, 3)]


def test_same_timestamp_reviews_follow_the_log_id_order() -> None:
    """A duplicated ``(card_id, review_time)`` pair is ordered by ``id``."""
    logs = [
        FakeLog(
            id=9,
            card_id=0,
            rating=4,
            review_time=START + timedelta(days=2),
            elapsed_study_days=2,
        ),
        FakeLog(id=3, card_id=0, rating=1, review_time=START, elapsed_study_days=0),
        FakeLog(
            id=8,
            card_id=0,
            rating=2,
            review_time=START + timedelta(days=2),
            elapsed_study_days=2,
        ),
    ]
    # ids 8 and 9 share a timestamp; 8 sorts first, whatever the input order.
    expected = [[(1, 0), (2, 2)], [(1, 0), (2, 2), (4, 2)]]
    assert _native.build_items(to_sequences(logs)) == expected
    assert _native.build_items(to_sequences(list(reversed(logs)))) == expected


# --------------------------------------------------------------------------- #
# The fit: bit-identical parameters
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("label", "log_count", "card_count", "seed"), CORPORA)
def test_parameters_are_bit_identical(
    label: str, log_count: int, card_count: int, seed: int
) -> None:
    logs = make_corpus(log_count, card_count, seed)
    sequences = to_sequences(logs)
    item_count = len(_reference_build_items(logs))

    reference_started = time.perf_counter()
    reference = _reference_optimize(logs)
    reference_ms = (time.perf_counter() - reference_started) * 1000.0

    native_started = time.perf_counter()
    native = _native.compute_parameters(sequences)
    native_ms = (time.perf_counter() - native_started) * 1000.0

    assert len(native) == EXPECTED_PARAMETER_COUNT
    assert len(reference) == EXPECTED_PARAMETER_COUNT
    assert all(math.isfinite(value) for value in native)

    mismatched = [
        index
        for index, (actual, expected) in enumerate(zip(native, reference, strict=True))
        if _f32_key(actual) != _f32_key(expected)
    ]
    assert not mismatched, (
        f"{label}: parameters {mismatched} differ; sizes {len(native)}/{len(reference)}; "
        f"native={native!r} reference={reference!r}"
    )

    _record_timing(
        label,
        logs=log_count,
        cards=card_count,
        items=item_count,
        max_abs_diff=_max_abs_diff(native, reference),
        reference_ms=round(reference_ms, 1),
        native_ms=round(native_ms, 1),
    )


def test_both_paths_are_deterministic_across_calls() -> None:
    """The crate seeds its training RNG, so repetition cannot drift."""
    logs = make_corpus(1_000, 40, 99)
    sequences = to_sequences(logs)
    assert [_f32_key(value) for value in _native.compute_parameters(sequences)] == [
        _f32_key(value) for value in _native.compute_parameters(sequences)
    ]
    assert [_f32_key(value) for value in _reference_optimize(logs)] == [
        _f32_key(value) for value in _reference_optimize(logs)
    ]


def test_the_large_corpora_actually_train() -> None:
    """Guard against a vacuous parity suite.

    ``fsrs 6.6.2`` filters ``(card, interval)`` outliers out of the training set
    (``dataset.rs::prepare_training_data``) and then returns
    ``DEFAULT_PARAMETERS`` untouched when fewer than 8 items survive, or the
    initialized vector when fewer than 64 do (``training.rs`` lines 337-354).

    On the 400- and 1 000-log corpora almost everything is filtered and the
    reference returns ``DEFAULT_PARAMETERS`` verbatim, so ``test_parameters_are_
    bit_identical`` there compares defaults to defaults. That still proves parity,
    but it would also pass if our wrapper returned the defaults unconditionally.
    These two corpora do train, so require them to differ from the defaults.
    """
    for label, log_count, card_count, seed in CORPORA:
        if log_count < 5_000:
            continue
        native = _native.compute_parameters(
            to_sequences(make_corpus(log_count, card_count, seed))
        )
        assert any(
            _f32_key(value) != _f32_key(default)
            for value, default in zip(native, DEFAULT_FSRS6_PARAMETERS, strict=True)
        ), f"{label}: the fit equals DEFAULT_PARAMETERS, so parity is vacuous here"


def test_small_corpora_short_circuit_to_the_defaults_like_the_reference() -> None:
    """Pin the reference's own short circuit; parity means reproducing it.

    Not a defect of this port: ``fsrs_rs_python 0.9.3`` does the same, which is why
    the bit-identity assertion above passes. Documented because it means an
    optimizer run slightly above the 400-review threshold can legitimately return
    the preset's existing defaults.
    """
    for label, log_count, card_count, seed in CORPORA:
        if log_count >= 5_000:
            continue
        native = _native.compute_parameters(
            to_sequences(make_corpus(log_count, card_count, seed))
        )
        assert all(
            _f32_key(value) == _f32_key(default)
            for value, default in zip(native, DEFAULT_FSRS6_PARAMETERS, strict=True)
        ), f"{label}: expected the reference's default short circuit"


def test_current_parameters_do_not_influence_the_fit() -> None:
    """Trap T6: ``fsrs-rs-python`` ignores ``FSRS(parameters=...)`` when fitting."""
    logs = make_corpus(1_000, 40, 1234)
    default = _reference_optimize(logs)
    perturbed = _reference_optimize(logs, [1.0] * EXPECTED_PARAMETER_COUNT)
    assert [_f32_key(value) for value in default] == [_f32_key(value) for value in perturbed]

    native = _native.compute_parameters(to_sequences(logs))
    assert [_f32_key(value) for value in native] == [_f32_key(value) for value in default]


def test_short_term_disabled_matches_the_reference() -> None:
    """``enable_short_term=False`` must reach the crate unchanged."""
    logs = make_corpus(1_000, 40, 5678)
    reference = _reference_optimize(logs, enable_short_term=False)
    native = _native.compute_parameters(to_sequences(logs), enable_short_term=False)
    assert [_f32_key(value) for value in native] == [_f32_key(value) for value in reference]


# --------------------------------------------------------------------------- #
# Negative cases
# --------------------------------------------------------------------------- #


def test_fewer_than_four_hundred_reviews_is_rejected() -> None:
    logs = make_corpus(MIN_OPTIMIZATION_REVIEWS - 1, 10, 4242)
    with pytest.raises(ValueError) as error:
        _native.compute_parameters(to_sequences(logs))
    assert str(error.value) == "399 reviews; at least 400 are required"


def test_a_corpus_with_no_positive_gap_is_rejected() -> None:
    """400 reviews, all same-day: nothing to fit."""
    logs = [
        FakeLog(id=index, card_id=0, rating=3, review_time=START, elapsed_study_days=0)
        for index in range(MIN_OPTIMIZATION_REVIEWS)
    ]
    with pytest.raises(ValueError) as error:
        _native.compute_parameters(to_sequences(logs))
    assert (
        str(error.value)
        == "no reviews span more than one study day, so no long-term fit is possible"
    )


def test_empty_input_is_rejected() -> None:
    with pytest.raises(ValueError) as error:
        _native.compute_parameters([])
    assert str(error.value) == "0 reviews; at least 400 are required"


def test_the_wrong_parameter_count_message_is_the_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pin the message a mis-sized fit must produce.

    The Rust twin of this guard is covered by
    ``optimizer::tests::a_wrong_length_parameter_vector_is_rejected``; this test
    pins the *text*, because the Phase 4 service raises it verbatim. Replacing the
    module-level ``FSRS`` is the only way to reach the branch from Python without
    changing either implementation.
    """

    class _TruncatedFit:
        def __init__(self, parameters: list[float]) -> None:
            self.parameters = parameters

        def compute_parameters(self, items: list[FSRSItem], **_: Any) -> list[float]:
            return [0.0] * (EXPECTED_PARAMETER_COUNT - 1)

    monkeypatch.setattr("tests.parity.test_optimizer_parity.FSRS", _TruncatedFit)
    logs = make_corpus(MIN_OPTIMIZATION_REVIEWS, 10, 4243)
    with pytest.raises(InsufficientReviewHistory) as error:
        _reference_optimize(logs)
    assert str(error.value) == "optimizer returned 20 parameters, expected 21"


# --------------------------------------------------------------------------- #
# Policy
# --------------------------------------------------------------------------- #


def _reference_policy(
    review_count: int,
    card_count: int,
    last_review_count: int | None,
    days_since_last: int | None,
) -> dict[str, Any]:
    """Section 5 of ``docs/plans/optimizer-reference.md``, transcribed."""
    if review_count < MIN_OPTIMIZATION_REVIEWS:
        state = "insufficient"
    elif last_review_count is None:
        state = "due"
    elif review_count >= last_review_count * 2 and (days_since_last or 0) >= OPTIMIZATION_DUE_DAYS:
        state = "due"
    else:
        state = "waiting"

    return {
        "review_count": review_count,
        "card_count": card_count,
        "can_optimize": review_count >= MIN_OPTIMIZATION_REVIEWS,
        "recommended": review_count >= RECOMMENDED_OPTIMIZATION_REVIEWS,
        "is_due": state == "due",
        "reviews_since_last": (
            review_count if last_review_count is None else max(0, review_count - last_review_count)
        ),
        "next_due_at_review_count": (
            MIN_OPTIMIZATION_REVIEWS if last_review_count is None else last_review_count * 2
        ),
    }


POLICY_COUNTS = (0, 1, 399, 400, 401, 799, 800, 999, 1_000, 1_001, 5_000)
POLICY_PRIOR_RUNS = ((None, None),) + tuple(
    (last, days) for last in (0, 400, 800) for days in (0, 29, 30, 31, 365)
)
POLICY_CASES = [
    (review_count, last, days)
    for review_count in POLICY_COUNTS
    for last, days in POLICY_PRIOR_RUNS
]


@pytest.mark.parametrize(("review_count", "last_review_count", "days_since_last"), POLICY_CASES)
def test_optimization_status_matches_the_reference_policy(
    review_count: int, last_review_count: int | None, days_since_last: int | None
) -> None:
    expected = _reference_policy(review_count, 7, last_review_count, days_since_last)
    assert (
        _native.optimization_status(review_count, 7, last_review_count, days_since_last) == expected
    )


def test_the_policy_and_the_fit_agree_on_the_four_hundred_review_boundary() -> None:
    """The service short-circuit and the native guard share one threshold."""
    assert _native.optimization_status(399, 1, None, None)["can_optimize"] is False
    assert _native.optimization_status(400, 1, None, None)["can_optimize"] is True

    too_short = to_sequences(make_corpus(399, 10, 20240505))
    assert sum(len(sequence) for sequence in too_short) == 399
    with pytest.raises(ValueError, match="at least 400 are required"):
        _native.compute_parameters(too_short)
