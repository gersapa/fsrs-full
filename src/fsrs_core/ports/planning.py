"""Planning math port: pure FSRS primitives used by schedule policy.

These functions are the only FSRS math FSRS Helper-style policy needs. They are
pure: no persistence, no ``datetime``, no timezone and no UUID. Day counts are
whole days, ``retrievability_at_seconds`` takes raw elapsed seconds instead, and
``decay`` is the negative FSRS-6 exponent ``-w[20]``.

The weighted selection, easy-day modifiers, advance/postpone, flatten, break and
sibling-dispersion algorithms are application policy and deliberately do not
belong to this port.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class PlanningMath(Protocol):
    """Pure FSRS math for schedule-planning policy."""

    def next_interval(
        self,
        stability: float,
        desired_retention: float,
        decay: float,
        maximum_interval: int,
    ) -> int:
        """Next interval in days, rounded half-to-even and capped.

        ``decay`` is negative (``-w[20]``).
        """

    def retrievability_at(
        self,
        stability: float,
        elapsed_days: int,
        decay: float,
    ) -> float:
        """Recall probability after ``elapsed_days`` for an explicit decay."""

    def retrievability_at_seconds(
        self,
        stability: float,
        seconds_elapsed: int,
        decay: float,
    ) -> float:
        """Recall probability after raw ``seconds_elapsed`` for an explicit decay.

        This is wall-clock elapsed time, not a study-calendar day count:
        fractional days are ``seconds_elapsed / 86_400``. At an exact multiple
        of 86,400 seconds the result equals :meth:`retrievability_at` bit for
        bit. Study-day clamping remains application policy.
        """

    def fuzz_bounds(
        self,
        interval_days: int,
        last_interval_days: int,
        maximum_interval: int,
    ) -> tuple[int, int]:
        """FSRS Helper fuzz bounds, including the previous-interval rule.

        This is not the py-fsrs ``fuzz_range``: there is no short-interval early
        exit and the result is the set of candidate days for load balancing.
        """
