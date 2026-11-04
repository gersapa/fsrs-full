"""Rust parameter optimizer.

The fit and the due policy both live in ``crates/fsrs-full-core``; this adapter
turns review logs into the ``(rating, delta_t)`` sequences the native module
accepts and maps the result into domain DTOs. It deliberately mirrors the
reference adapter in ``fsrs_cards`` item for item, including its error messages,
so a caller cannot tell which implementation produced a fit.

Nothing here persists anything: the caller owns the preset and decides whether to
apply the returned vector.
"""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Iterable, Sequence

from fsrs_core import _native
from fsrs_core.domain.optimizer import OptimizationFit, OptimizationStatus
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.kernel.errors import InsufficientReviewHistory
from fsrs_core.kernel.ids import CardId

#: Below this many logs the fit is mostly noise. Anki historically required 400
#: reviews; more data is meaningfully better, so the UI also recommends 1,000.
MIN_OPTIMIZATION_REVIEWS = 400
RECOMMENDED_OPTIMIZATION_REVIEWS = 1_000

#: FSRS-6 fits exactly 21 weights.
EXPECTED_PARAMETER_COUNT = 21


def build_sequences(logs: Iterable[ReviewLog]) -> list[list[tuple[int, int]]]:
    """Group logs per card and reduce them to ``(rating, delta_t)`` pairs.

    Ordering is total and load-bearing: cards in first-seen order, reviews within a
    card by ``(review_time, id)``. ``delta_t`` is ``elapsed_study_days`` -- the
    whole-day gap the study calendar measured, never a value re-derived here.

    Item *snapshots* are not built in Python: the cumulative-prefix rule lives in
    ``_native.compute_parameters``, so there is one implementation of it.
    """
    by_card: dict[CardId, list[ReviewLog]] = defaultdict(list)
    for log in logs:
        by_card[log.card_id].append(log)

    sequences: list[list[tuple[int, int]]] = []
    for card_logs in by_card.values():
        card_logs.sort(key=lambda log: (log.review_time, log.id))
        sequences.append([(int(log.rating), log.elapsed_study_days) for log in card_logs])
    return sequences


def _status_from(payload: dict[str, int | bool]) -> OptimizationStatus:
    return OptimizationStatus(
        review_count=payload["review_count"],
        card_count=payload["card_count"],
        can_optimize=bool(payload["can_optimize"]),
        recommended=bool(payload["recommended"]),
        is_due=bool(payload["is_due"]),
        reviews_since_last=payload["reviews_since_last"],
        next_due_at_review_count=payload["next_due_at_review_count"],
    )


class RustOptimizer:
    """FSRS-6 parameter optimizer backed by ``fsrs_core._native``."""

    def optimize(
        self,
        logs: Sequence[ReviewLog],
        current_parameters: Sequence[float],
    ) -> OptimizationFit:
        # ``current_parameters`` is intentionally unused: the reference adapter
        # passes it to ``FSRS(parameters=...)``, whose ``compute_parameters`` calls
        # the free ``fsrs::compute_parameters`` and therefore ignores it. Reproduced
        # exactly rather than "fixed" in either direction.
        del current_parameters

        started = time.perf_counter()

        if len(logs) < MIN_OPTIMIZATION_REVIEWS:
            raise InsufficientReviewHistory(
                f"{len(logs)} reviews; at least {MIN_OPTIMIZATION_REVIEWS} are required"
            )
        card_count = len({log.card_id for log in logs})
        sequences = build_sequences(logs)
        if not any(delta_t > 0 for sequence in sequences for _, delta_t in sequence):
            raise InsufficientReviewHistory(
                "no reviews span more than one study day, so no long-term fit is possible"
            )

        try:
            fitted = _native.compute_parameters(sequences, True, None)
        except ValueError as exc:  # the native guards re-state the two above
            raise InsufficientReviewHistory(str(exc)) from exc

        parameters = tuple(float(value) for value in fitted)
        if len(parameters) != EXPECTED_PARAMETER_COUNT:
            raise InsufficientReviewHistory(
                f"optimizer returned {len(parameters)} parameters, expected 21"
            )

        return OptimizationFit(
            parameters=parameters,
            review_count=len(logs),
            card_count=card_count,
            duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
        )

    def status(
        self,
        logs: Sequence[ReviewLog],
        last_optimized_at_review_count: int | None = None,
        days_since_last: int | None = None,
    ) -> OptimizationStatus:
        payload = _native.optimization_status(
            len(logs),
            len({log.card_id for log in logs}),
            last_optimized_at_review_count,
            days_since_last,
        )
        return _status_from(payload)
