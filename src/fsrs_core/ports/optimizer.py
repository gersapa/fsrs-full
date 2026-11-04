"""Parameter optimizer port."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from fsrs_core.domain.optimizer import OptimizationFit, OptimizationStatus
from fsrs_core.domain.review_log import ReviewLog


class ParameterOptimizer(Protocol):
    """Fits FSRS-6 weights from stored review logs and reports the due policy.

    The optimizer is a pure function of history: it never schedules a card, never
    writes a due date, and never persists a preset. The caller owns the preset and
    decides whether to apply the returned vector.

    ``status`` lives on the same port as ``optimize`` because the 400/1,000 review
    thresholds and the "30 days and twice the reviews" rule are part of the FSRS
    optimization policy and are implemented in the same native crate. Keeping both
    methods here lets the application layer use them without importing
    ``fsrs_core._native``.
    """

    def optimize(
        self,
        logs: Sequence[ReviewLog],
        current_parameters: Sequence[float],
    ) -> OptimizationFit:
        """Fit a fresh 21-parameter vector.

        ``current_parameters`` is accepted for API symmetry with the reference
        adapter but does **not** influence the fit: ``fsrs 6.6.2`` always starts
        from scratch. It is not a seed and not a prior.

        :raises InsufficientReviewHistory: fewer than 400 logs, no review spanning
            more than one study day, or a fit that did not return 21 parameters.
        """
        ...

    def status(
        self,
        logs: Sequence[ReviewLog],
        last_optimized_at_review_count: int | None = None,
        days_since_last: int | None = None,
    ) -> OptimizationStatus:
        """Evaluate the "optimization is due" policy for the logs' preset."""
        ...
