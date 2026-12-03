"""Type stubs for the Rust core of :mod:`fsrs_core`.

This module is a compiled extension built by maturin from
``crates/fsrs-full-py`` and is not meant to be imported directly by application
code. The stable, documented surface is :mod:`fsrs_core` itself; the adapters in
``fsrs_core.adapters.fsrs`` are the only Python code that touches these
functions.

Design rules that hold for every function below:

* Only plain primitives cross the boundary: no ``datetime``, no ``timedelta``, no
  ``ZoneInfo``, no UUID, no database row.
* Elapsed time is normally passed *in* as ``elapsed_engine_days`` -- a count of
  study days produced by :class:`fsrs_core.kernel.study_calendar.StudyCalendar`.
  Rust never derives it from a timestamp. The ``*_seconds`` helpers are the
  documented exception: they accept raw wall-clock seconds and bypass the
  study-calendar clamp.
* Durations are integer microseconds, never floats.
* No result is ever returned as a ``dict`` on a hot path; hot results are
  tuples.
"""

from __future__ import annotations

from collections.abc import Sequence

__version__: str
"""Version of the compiled extension, equal to the distribution version."""

def validate_config(
    weights: Sequence[float],
    desired_retention: float,
    learning_steps_us: Sequence[int],
    relearning_steps_us: Sequence[int],
    maximum_interval: int,
) -> None:
    """Validate a scheduler configuration.

    Mirrors ``py-fsrs 6.3.2``'s ``Scheduler.__init__``, which validates *only* the
    weight vector: ``weights`` must have exactly 21 elements, each within its
    documented bounds. The remaining arguments are checked for the invariants the
    formulas need (``0 < desired_retention < 1``, non-negative steps, a positive
    ``maximum_interval``); those cannot be violated by a
    :class:`fsrs_core.domain.config.SchedulerConfig`.

    :param weights: The 21 FSRS-6 weights, ``w[0]`` ..= ``w[20]``.
    :param desired_retention: Target recall probability, ``0 < r < 1``.
    :param learning_steps_us: Learning steps in microseconds, ascending.
    :param relearning_steps_us: Relearning steps in microseconds, ascending.
    :param maximum_interval: Largest interval the scheduler may produce, in days.
    :raises ValueError: If any parameter is out of bounds. The message is
        byte-identical to ``py-fsrs``: it starts with
        ``"One or more parameters are out of bounds:"`` and continues with one
        ``parameters[i] = value is out of bounds: (lower, upper)`` line per
        offending weight, with floats rendered exactly as Python's ``str()``
        renders them. A wrong-length vector raises
        ``"Expected 21 parameters, got N."``.
    """

def review(
    state: int,
    step: int | None,
    stability: float | None,
    difficulty: float | None,
    rating: int,
    elapsed_engine_days: int,
    weights: Sequence[float],
    desired_retention: float,
    learning_steps_us: Sequence[int],
    relearning_steps_us: Sequence[int],
    maximum_interval: int,
    enable_fuzzing: bool,
    fuzz_draw: float | None = None,
) -> tuple[int, int | None, float, float, int]:
    """Advance a card by exactly one review.

    :param state: Domain state: ``0`` new, ``1`` learning, ``2`` review,
        ``3`` relearning.
    :param step: Index into the learning/relearning step list, ``None`` when the
        card is not stepping.
    :param stability: Stability in days, ``None`` for a never-reviewed card.
    :param difficulty: Difficulty in ``1..=10``, ``None`` for a never-reviewed
        card.
    :param rating: ``1`` again, ``2`` hard, ``3`` good, ``4`` easy.
    :param elapsed_engine_days: Study days since the previous review, as counted
        by the Python study calendar (``0`` means same day).
    :param weights: The 21 FSRS-6 weights.
    :param desired_retention: Target recall probability, ``0 < r < 1``.
    :param learning_steps_us: Learning steps in microseconds.
    :param relearning_steps_us: Relearning steps in microseconds.
    :param maximum_interval: Largest interval the scheduler may produce, in days.
    :param enable_fuzzing: Whether to fuzz the interval. Parity runs pass
        ``False``.
    :param fuzz_draw: Injected uniform draw in ``[0, 1)``. ``None`` uses the
        crate RNG; a value is used verbatim so both implementations can be
        compared exactly.
    :returns: ``(state, step, stability, difficulty, interval_micros)``. The
        interval is the raw ``timedelta`` equivalent: minutes while the card is
        stepping, days once it is in review.
    :raises ValueError: If the configuration or the card state is invalid.
    """

class NativeScheduler:
    """Prevalidated parameters for repeated review calls.

    Construction validates the weights and configuration once. The methods then
    reuse the cached decay/factor values, step lists and bounds instead of
    re-extracting them from Python on every call. The public scheduler port uses
    this internally; application code should normally use ``PyFsrsEngine``.
    """

    def __init__(
        self,
        weights: Sequence[float],
        desired_retention: float,
        learning_steps_us: Sequence[int],
        relearning_steps_us: Sequence[int],
        maximum_interval: int,
        enable_fuzzing: bool,
    ) -> None: ...

    def review(
        self,
        state: int,
        step: int | None,
        stability: float | None,
        difficulty: float | None,
        rating: int,
        elapsed_engine_days: int,
        enable_fuzzing: bool,
        fuzz_draw: float | None = None,
    ) -> tuple[int, int | None, float, float, int]: ...

    def retrievability(
        self,
        stability: float | None,
        elapsed_engine_days: int,
    ) -> float: ...

    def retrievability_seconds(
        self,
        stability: float | None,
        seconds_elapsed: int,
    ) -> float:
        """Recall probability after raw ``seconds_elapsed`` seconds.

        Uses fractional days (``seconds_elapsed / 86400.0``) and bypasses the
        study-calendar clamp. Returns ``0.0`` when ``stability`` is ``None``.
        """
        ...

    def preview(
        self,
        state: int,
        step: int | None,
        stability: float | None,
        difficulty: float | None,
        elapsed_engine_days: int,
    ) -> list[tuple[int, int, int | None, float, float, int]]:
        """Return one ``(rating, state, step, stability, difficulty, micros)``
        row per rating in ``1..4`` with fuzzing disabled."""
        ...

def retrievability(
    weights: Sequence[float],
    desired_retention: float,
    stability: float | None,
    elapsed_engine_days: int,
) -> float:
    """Probability that a card is recalled after ``elapsed_engine_days`` days.

    The elapsed count is clamped at zero, matching ``py-fsrs``.

    :returns: A probability in ``[0, 1]``, or ``0.0`` when ``stability`` is
        ``None`` (a card that has never been reviewed).
    """

def retrievability_seconds(
    weights: Sequence[float],
    desired_retention: float,
    stability: float | None,
    seconds_elapsed: int,
) -> float:
    """Probability that a card is recalled after raw ``seconds_elapsed`` seconds.

    Uses the same FSRS-6 curve with fractional days (``seconds_elapsed /
    86400.0``). This is the seconds-resolution analogue of
    :func:`retrievability`: it measures raw wall-clock elapsed time and bypasses
    the study-calendar clamp. At exact day multiples it matches
    :func:`retrievability` bit for bit.

    ``seconds_elapsed`` must be non-negative and fit in 32 bits; otherwise
    ``ValueError`` is raised.

    :returns: A probability in ``[0, 1]``, or ``0.0`` when ``stability`` is
        ``None`` (a card that has never been reviewed).
    """

def compute_parameters(
    sequences: Sequence[Sequence[tuple[int, int]]],
    enable_short_term: bool = True,
    num_relearning_steps: int | None = None,
) -> list[float]:
    """Fit the 21 FSRS-6 weights to a review history.

    ``sequences`` is one entry per card, each a ``(rating, delta_t)`` list sorted
    by ``(review_time, review_log_id)``. The current parameter vector is *not* an
    input: like ``fsrs-rs-python 0.9.3``, the fit always starts from scratch, so
    passing the previous vector would have no effect even if it were accepted.

    :returns: 21 floats, the exact ``f32`` values produced by the ``fsrs`` crate,
        widened losslessly to Python ``float``.
    :raises ValueError: If there is too little history or no positive time gap.
        The three guards and their messages mirror the reference adapter:
        ``"<n> reviews; at least 400 are required"``,
        ``"no reviews span more than one study day, so no long-term fit is
        possible"`` and
        ``"optimizer returned <n> parameters, expected 21"``.
    """

def fuzz_range(interval_days: int, maximum_interval: int) -> tuple[int, int]:
    """Inclusive ``(low, high)`` fuzz bounds for an interval, in days.

    ``interval_days`` is a whole number of days -- the ``timedelta.days`` value
    ``py-fsrs`` fuzzes -- and the result is in days as well.

    Intervals below 2.5 days are never fuzzed and yield ``(low, low)``, mirroring
    the reference's early exit. The computation is deterministic and matches
    ``py-fsrs``' ``_get_fuzz_range`` exactly, including its round-half-to-even
    rounding.

    .. warning::
        ``high`` is not a hard ceiling on the *fuzzed* interval: the reference
        draws ``random() * (high - low + 1) + low`` and rounds, which can land one
        day past ``high``. Only ``maximum_interval`` stops it. Reproduced
        deliberately.
    """

def next_interval(
    stability: float,
    desired_retention: float,
    decay: float,
    maximum_interval: int,
) -> int:
    """Next review interval in whole days for an explicit retention and decay.

    ``decay`` is the **negative** FSRS-6 exponent ``-w[20]`` (for example
    ``-0.1542``); positive values are rejected. The raw interval is rounded
    half-to-even, floored at one day, then capped at ``maximum_interval``.

    FSRS Helper's ``utils.next_interval`` is uncapped; pass the preset's
    ``maximum_interval`` to reproduce the scheduler's behaviour, or a very large
    value to obtain the uncapped helper value.
    """

def retrievability_at(stability: float, elapsed_days: int, decay: float) -> float:
    """Recall probability after ``elapsed_days`` for an explicit decay.

    ``decay`` is the negative FSRS-6 exponent ``-w[20]``. ``elapsed_days`` is a
    non-negative whole-day count; ``0`` returns ``1.0``. This is the same formula
    as :func:`retrievability`, but without a preset parameter vector.
    """

def retrievability_at_seconds(
    stability: float,
    seconds_elapsed: int,
    decay: float,
) -> float:
    """Recall probability after raw ``seconds_elapsed`` for an explicit decay.

    The seconds-resolution sibling of :func:`retrievability_at`. ``decay`` is
    the negative FSRS-6 exponent ``-w[20]``. ``seconds_elapsed`` is a
    non-negative raw wall-clock second count that must fit in 32 bits; ``0``
    returns ``1.0``.
    """

def fuzz_bounds(
    interval_days: int,
    last_interval_days: int,
    maximum_interval: int,
) -> tuple[int, int]:
    """FSRS Helper fuzz bounds, including the previous-interval lower bound.

    This is FSRS Helper's ``utils.get_fuzz_range``, **not** :func:`fuzz_range`:

    * there is no ``interval_days < 3`` early exit;
    * delta is computed from the original interval, then the centre interval is
      capped at ``maximum_interval`` before rounding;
    * when the interval grows past ``last_interval_days``, ``low`` is raised to
      ``last_interval_days + 1``;
    * both ends use round-half-to-even and the final result satisfies
      ``low <= high``.

    Load balancing selects a candidate day from these bounds; it must not use
    :func:`fuzz_range` or the engine's internal fuzz draw, which have py-fsrs
    semantics and can reach ``high + 1``.
    """

def optimization_status(
    review_count: int,
    card_count: int,
    last_optimized_at_review_count: int | None = None,
    last_optimized_days_ago: int | None = None,
) -> dict[str, int | bool]:
    """Evaluate the "optimization is due" policy for a preset.

    :param review_count: Reviews available for training.
    :param card_count: Distinct cards those reviews belong to.
    :param last_optimized_at_review_count: Review count at the last successful
        run, or ``None`` if there has never been one.
    :param last_optimized_days_ago: Days since the last successful run, or
        ``None``.
    :returns: ``review_count``, ``card_count``, ``can_optimize`` (``>= 400``),
        ``recommended`` (``>= 1000``), ``is_due``, ``reviews_since_last`` and
        ``next_due_at_review_count``.

    ``is_due`` follows the reference's single-state evaluation order, which is
    load-bearing: "insufficient" is tested *first*, so a corpus below 400 reviews
    is never due even when there has never been a run. Above that floor, a first
    run is due immediately; a repeat run needs both at least 30 days of age and at
    least twice the review count of the last run (inclusive). ``recommended`` is a
    separate flag, not a state.
    """

def build_items(
    sequences: Sequence[Sequence[tuple[int, int]]],
) -> list[list[tuple[int, int]]]:
    """Build the optimizer's training items.

    Applies the cumulative-snapshot rule of the reference implementation: for
    each card a snapshot is emitted whenever ``delta_t > 0``, and snapshots with
    no long-term review are dropped. Order is preserved exactly.

    The snapshots are *nested prefixes*, not disjoint windows: each one contains
    every earlier review of its card plus the review that closed the gap. This is
    what the ``fsrs`` crate trains on, and it is why the same review appears in
    several items.

    :returns: One ``[(rating, delta_t), ...]`` list per emitted item, in input
        order. Item order affects the fit, so it is never sorted.
    """

def simulate(
    config: dict[str, object],
    weights: Sequence[float],
    desired_retention: float,
    seed: int | None = None,
    existing_cards: Sequence[dict[str, object]] | None = None,
) -> dict[str, object]:
    """Run the upstream aggregate simulator.

    ``config`` combines the learner profile and the deck limits; see
    :class:`fsrs_core.domain.simulation.SimulationProfile` and
    :class:`~fsrs_core.domain.simulation.SimulationLimits` for the keys.

    All floats are ``f32`` widened to Python ``float``. Day indices are relative
    to simulation day 0. ``introduced_per_day`` is **cumulative**; the companion
    ``new_introduced_per_day`` is its per-day difference. ``seed=None`` means the
    upstream fixed seed 42, not "random".

    ``simulate`` rejects NEW cards (``stability <= 1e-9``); represent them through
    ``deck_size`` instead. Invalid probability rows raise ``ValueError`` rather
    than panicking.
    """

def expected_workload(
    config: dict[str, object],
    weights: Sequence[float],
    desired_retention: float,
    existing_cards: Sequence[dict[str, object]] | None = None,
) -> float:
    """Deterministic expected study seconds over the horizon.

    This is a dynamic-programming estimate, not a simulation. It ignores
    ``learn_limit``/``review_limit`` and caps its stability grid at 365 days.
    """

def optimal_retention(
    config: dict[str, object],
    weights: Sequence[float],
    existing_cards: Sequence[dict[str, object]] | None = None,
) -> float:
    """Brent search for the retention minimising seconds per memorised card.

    Bounded to ``[0.70, 0.95]`` by the upstream crate. **Slow**: 16–180
    simulations per evaluation, no cancellation. Do not call it on an
    interactive path.
    """

def extract_simulator_config(
    revlogs: Sequence[dict[str, object]],
    day_cutoff_seconds: int,
    smooth: bool = True,
) -> dict[str, object]:
    """Calibrate a learner profile from review logs.

    Each revlog has ``id_ms``, ``card_id``, ``button_chosen`` (1–4),
    ``review_kind`` (0 learning, 1 review, 2 relearning) and ``taken_millis``.
    Only durations below 20 minutes contribute to cost calibration.
    """
