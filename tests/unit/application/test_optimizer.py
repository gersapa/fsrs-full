"""Unit tests for FSRS-6 parameter optimization, ported from the consumer app.

One-to-one port of ``apps/api/tests/unit/content/test_optimizer.py``. The
expectations are unchanged; only the module paths moved:

* ``build_fsrs_items`` -> :func:`fsrs_core._native.build_items`, which returns the
  snapshots as plain ``[(rating, delta_t), ...]`` lists;
* ``optimize_parameters`` -> :func:`fsrs_core._native.compute_parameters`;
* ``InsufficientReviewHistory`` -> ``ValueError`` carrying the same message. The
  Phase 4 service wraps that in ``InsufficientReviewHistory(ValidationError)``
  without changing the text, so these assertions survive that move unchanged.

The native module is exercised directly here because the ``RustOptimizer``
adapter and ``OptimizerService`` arrive in Phase 4; their tests will keep the same
names and assertions.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from fsrs_core import _native

START = datetime(2026, 1, 1, tzinfo=UTC)

MIN_OPTIMIZATION_REVIEWS = 400
RECOMMENDED_OPTIMIZATION_REVIEWS = 1_000


@dataclass(frozen=True, slots=True)
class _Log:
    """A review log reduced to the fields the optimizer reads."""

    id: str
    card_id: str
    rating: int
    review_time: datetime
    elapsed_study_days: int


def _log(card_id: str, day: int, *, rating: int = 3, elapsed: int = 0) -> _Log:
    """The app test's helper, unchanged: the id sorts with the timestamp."""
    return _Log(
        id=f"{card_id}-{day}",
        card_id=card_id,
        rating=rating,
        review_time=START + timedelta(days=day),
        elapsed_study_days=elapsed,
    )


def _sequences(logs: list[_Log]) -> list[list[tuple[int, int]]]:
    """Group by card and sort by ``(review_time, id)``, as the adapter does."""
    by_card: dict[str, list[_Log]] = defaultdict(list)
    for log in logs:
        by_card[log.card_id].append(log)
    return [
        [
            (log.rating, log.elapsed_study_days)
            for log in sorted(card_logs, key=lambda log: (log.review_time, log.id))
        ]
        for card_logs in by_card.values()
    ]


def _items(logs: list[_Log]) -> list[list[tuple[int, int]]]:
    return _native.build_items(_sequences(logs))


def _optimize(logs: list[_Log]) -> list[float]:
    return _native.compute_parameters(_sequences(logs))


def _long_term_count(item: list[tuple[int, int]]) -> int:
    return sum(1 for _, delta_t in item if delta_t > 0)


def test_build_fsrs_items_emits_only_after_a_positive_gap() -> None:
    """``[(0,0), (0,4), (1,1), (4,3)]`` on one card yields two nested snapshots."""
    logs = [
        _log("a", 0, elapsed=0),
        _log("a", 0, rating=4, elapsed=0),
        _log("a", 1, elapsed=1),
        _log("a", 4, elapsed=3),
    ]
    items = _items(logs)
    assert len(items) == 2
    assert _long_term_count(items[0]) == 1
    assert _long_term_count(items[1]) == 2


def test_optimize_parameters_requires_enough_reviews() -> None:
    logs = [_log("a", index, elapsed=index) for index in range(10)]
    with pytest.raises(ValueError) as error:
        _optimize(logs)
    assert str(error.value) == "10 reviews; at least 400 are required"


def test_optimize_parameters_fits_twenty_one_weights() -> None:
    logs: list[_Log] = []
    for card in range(200):
        for index, (rating, gap) in enumerate(
            [(3, 0), (3, 1), (3, 3), (2, 7), (3, 15), (4, 30)]
        ):
            logs.append(_log(f"card-{card}", card * 40 + index, rating=rating, elapsed=gap))

    assert len(logs) >= RECOMMENDED_OPTIMIZATION_REVIEWS
    parameters = _optimize(logs)

    assert len(parameters) == 21
    assert all(value == value and abs(value) < 1e6 for value in parameters)
    assert all(math.isfinite(value) for value in parameters)

    status = _native.optimization_status(
        len(logs),
        len({log.card_id for log in logs}),
        None,
        None,
    )
    assert status["review_count"] == len(logs)
    assert status["card_count"] == 200
    assert status["can_optimize"] is True
    assert status["recommended"] is True


def test_a_history_without_a_positive_gap_is_rejected() -> None:
    logs = [_log(f"card-{card}", index, elapsed=0) for card in range(4) for index in range(100)]
    with pytest.raises(ValueError) as error:
        _optimize(logs)
    assert (
        str(error.value)
        == "no reviews span more than one study day, so no long-term fit is possible"
    )


def test_optimization_status_thresholds() -> None:
    just_short = _native.optimization_status(MIN_OPTIMIZATION_REVIEWS - 1, 10, None, None)
    allowed = _native.optimization_status(MIN_OPTIMIZATION_REVIEWS, 10, None, None)
    recommended = _native.optimization_status(RECOMMENDED_OPTIMIZATION_REVIEWS, 10, None, None)

    assert just_short["can_optimize"] is False
    assert just_short["is_due"] is False
    assert allowed["can_optimize"] is True
    assert allowed["is_due"] is True
    assert allowed["recommended"] is False
    assert recommended["recommended"] is True


def test_optimization_status_waiting_after_a_recent_run() -> None:
    status = _native.optimization_status(900, 30, 400, 10)
    assert status["is_due"] is False
    assert status["reviews_since_last"] == 500
    assert status["next_due_at_review_count"] == 800

    mature = _native.optimization_status(900, 30, 400, 30)
    assert mature["is_due"] is True
