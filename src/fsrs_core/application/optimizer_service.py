"""Parameter optimization service.

Fit and status only. This service **never** touches a ``UnitOfWork``, never imports
a repository, and never writes a scheduling preset: optimizing parameters is a pure
computation over review history, and applying the result is the caller's decision.

The optimization policy itself (400/1,000 review thresholds, the "30 days and twice
the reviews" due rule) lives in ``crates/fsrs-full-core/src/policy.rs`` and reaches
this service through the :class:`fsrs_core.ports.optimizer.ParameterOptimizer`
port, so the application layer never imports the native module.
"""

from __future__ import annotations

from collections.abc import Sequence

from fsrs_core.domain.optimizer import (
    OptimizationFit,
    OptimizationOutcome,
    OptimizationStatus,
)
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.ports.optimizer import ParameterOptimizer


class OptimizerService:
    """Fits FSRS-6 parameters from a preset's review logs."""

    def __init__(self, optimizer: ParameterOptimizer) -> None:
        self._optimizer = optimizer

    def status(
        self,
        logs: Sequence[ReviewLog],
        last_optimized_at_review_count: int | None = None,
        days_since_last: int | None = None,
    ) -> OptimizationStatus:
        """Whether an optimization can run, is recommended, and is due.

        ``review_count`` and ``card_count`` are counted for the preset being
        optimized. Pass ``None`` for both last-run arguments when the preset has
        never been optimized.
        """
        return self._optimizer.status(
            logs, last_optimized_at_review_count, days_since_last
        )

    def fit(
        self,
        logs: Sequence[ReviewLog],
        current_parameters: Sequence[float],
    ) -> OptimizationFit:
        """Fit a fresh 21-parameter vector, without applying or storing it.

        :raises InsufficientReviewHistory: fewer than 400 logs, no review spanning
            more than one study day, or a fit that did not return 21 parameters.
            The messages are the reference adapter's, verbatim.
        """
        return self._optimizer.optimize(logs, current_parameters)

    def optimize(
        self,
        logs: Sequence[ReviewLog],
        current_parameters: Sequence[float],
        last_optimized_at_review_count: int | None = None,
        days_since_last: int | None = None,
    ) -> OptimizationOutcome:
        """Evaluate the policy and fit in one call.

        ``status`` is evaluated *before* the fit and against the same history, so
        the outcome explains why the fit ran. Neither step persists anything.
        """
        previous = tuple(float(p) for p in current_parameters)
        status = self.status(logs, last_optimized_at_review_count, days_since_last)
        fit = self.fit(logs, previous)
        return OptimizationOutcome(fit=fit, previous_parameters=previous, status=status)
