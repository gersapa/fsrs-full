"""Parameter-optimization DTOs.

These are the *results* of an optimization. The core never persists them: the
caller decides whether a fit is applied to a preset. Keeping the DTOs here (rather
than in the adapter) lets ports and application services talk about a fit without
depending on the native module.
"""

from __future__ import annotations

from dataclasses import dataclass

from fsrs_core.kernel.errors import ValidationError

#: FSRS-6 always fits exactly this many weights.
PARAMETER_COUNT = 21


def _coerce_parameters(
    count: int,
    parameters: tuple[float, ...],
) -> tuple[float, ...]:
    """Normalise a weight vector to ``(count,)`` floats."""
    if len(parameters) != count:
        raise ValidationError(f"expected {count} parameters, got {len(parameters)}")
    return tuple(float(p) for p in parameters)


@dataclass(frozen=True, slots=True)
class OptimizationFit:
    """One successful parameter fit.

    ``parameters`` are the 21 ``f32`` weights the optimizer produced, widened
    losslessly to Python floats. ``review_count`` counts *all* logs handed to the
    fit and ``card_count`` the distinct cards among them, matching the reference
    adapter's reporting (both are counted for the preset, not the user).
    """

    parameters: tuple[float, ...]
    review_count: int
    card_count: int
    duration_ms: int

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "parameters", _coerce_parameters(PARAMETER_COUNT, self.parameters)
        )
        if self.review_count < 0 or self.card_count < 0:
            raise ValidationError("review_count and card_count must be non-negative")
        if self.duration_ms < 0:
            raise ValidationError("duration_ms must be non-negative")


@dataclass(frozen=True, slots=True)
class OptimizationStatus:
    """Whether an optimization can run, is recommended, and is due.

    Field names mirror the native ``optimization_status`` mapping one to one.
    The three flags are independent:

    * ``can_optimize`` -- at least 400 reviews are available;
    * ``recommended`` -- at least 1,000 reviews are available;
    * ``is_due`` -- the "due" policy, which is only reachable at 400+ reviews: a
      first run is due immediately, a repeat run needs both 30 days of age and at
      least twice the review count of the previous run (inclusive).
    """

    review_count: int
    card_count: int
    can_optimize: bool
    recommended: bool
    is_due: bool
    reviews_since_last: int
    next_due_at_review_count: int


@dataclass(frozen=True, slots=True)
class OptimizationOutcome:
    """A fit together with the status it was evaluated against.

    ``previous_parameters`` is the vector the caller held before the fit. It is
    *not* an input to the fit -- ``fsrs 6.6.2`` always starts from scratch -- it is
    returned so the caller can show a diff before replacing a preset.
    """

    fit: OptimizationFit
    previous_parameters: tuple[float, ...]
    status: OptimizationStatus

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "previous_parameters",
            _coerce_parameters(PARAMETER_COUNT, self.previous_parameters),
        )
