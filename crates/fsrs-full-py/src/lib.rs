//! PyO3 bindings exposing the FSRS Full core as `fsrs_core._native`.
//!
//! This module is a thin, allocation-light adapter: it converts Python
//! primitives to the plain Rust types in [`fsrs_full_core`] and back, and maps
//! [`FsrsError`] to the exception types the Python package expects.
//!
//! Nothing here knows about `datetime`, `timedelta`, timezones or IDs — those
//! stay in Python. The hottest entry point, [`review`], takes and returns plain
//! numbers and a tuple, never a dict.
//!
//! The scheduler half (`validate_config`, `review`, `retrievability`,
//! `fuzz_range`) landed in Phase 2; the optimizer half (`compute_parameters`,
//! `build_items`, `optimization_status`) in Phase 3.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyAnyMethods, PyDict, PyFloat, PyList, PyModule};

use fsrs_full_core::fuzz;
use fsrs_full_core::memory;
use fsrs_full_core::optimizer;
use fsrs_full_core::params::{bound_violations, SchedulerParams, WEIGHT_COUNT};
use fsrs_full_core::policy;
use fsrs_full_core::scheduler;
use fsrs_full_core::simulation::{RevlogInput, SimulatedCard, SimulationLimits, SimulationProfile};
use fsrs_full_core::types::{CardState, MemoryState, Rating, ReviewInput, SchedState};
use fsrs_full_core::FsrsError;

/// Render a float exactly as Python's `str()` would.
///
/// The out-of-bounds message interpolates raw floats, and Python's shortest
/// round-trip repr (`100.0`, `0.001`, `1e-05`) is not what Rust's `Display`
/// produces (`100`, `0.001`, `0.00001`). Rather than reimplement `float_repr`,
/// this asks the interpreter itself; it only runs on the error path.
fn py_float_str(py: Python<'_>, value: f64) -> PyResult<String> {
    Ok(PyFloat::new(py, value)
        .str()?
        .to_string_lossy()
        .into_owned())
}

/// Format the `py-fsrs` out-of-bounds `ValueError`, byte for byte.
///
/// ```text
/// One or more parameters are out of bounds:
/// parameters[3] = -1.0 is out of bounds: (0.001, 100.0)
/// ```
fn out_of_bounds_error(py: Python<'_>, violations: &[FsrsError]) -> PyResult<PyErr> {
    let mut message = String::from("One or more parameters are out of bounds:");
    for violation in violations {
        let FsrsError::OutOfBounds {
            index,
            value,
            lower,
            upper,
        } = violation
        else {
            continue;
        };
        message.push('\n');
        message.push_str(&format!(
            "parameters[{index}] = {} is out of bounds: ({}, {})",
            py_float_str(py, *value)?,
            py_float_str(py, *lower)?,
            py_float_str(py, *upper)?,
        ));
    }
    Ok(PyValueError::new_err(message))
}

/// Convert a Python weight sequence into the fixed-size array the core wants.
///
/// `py-fsrs` reports a wrong length as `"Expected 21 parameters, got N."`, so
/// that message is reproduced rather than left to PyO3's generic conversion
/// error.
fn weights_array(weights: &[f64]) -> PyResult<[f64; WEIGHT_COUNT]> {
    weights.try_into().map_err(|_| {
        PyValueError::new_err(format!(
            "Expected {WEIGHT_COUNT} parameters, got {}.",
            weights.len()
        ))
    })
}

/// Reject any weight outside its bounds with the reference's message.
fn check_weights(py: Python<'_>, weights: &[f64; WEIGHT_COUNT]) -> PyResult<()> {
    let violations = bound_violations(weights);
    if violations.is_empty() {
        Ok(())
    } else {
        Err(out_of_bounds_error(py, &violations)?)
    }
}

/// Require a positive, finite scalar.
fn require_positive_finite(value: f64, name: &str) -> PyResult<()> {
    if !value.is_finite() || value <= 0.0 {
        return Err(PyValueError::new_err(format!(
            "{name} must be a positive finite number"
        )));
    }
    Ok(())
}

/// Require a retention strictly inside `(0, 1)`.
fn require_retention(value: f64) -> PyResult<()> {
    if !value.is_finite() || !(0.0 < value && value < 1.0) {
        return Err(PyValueError::new_err(
            "desired_retention must be between 0 and 1",
        ));
    }
    Ok(())
}

/// Require the negative FSRS-6 decay exponent (`-w[20]`).
fn require_decay(value: f64) -> PyResult<()> {
    if !value.is_finite() || value >= 0.0 {
        return Err(PyValueError::new_err(
            "decay must be a negative finite number",
        ));
    }
    Ok(())
}

/// Convert a non-negative day count to `u32` with a `ValueError` on overflow.
fn day_count(value: i64, name: &str) -> PyResult<u32> {
    if value < 0 {
        return Err(PyValueError::new_err(format!(
            "{name} must be non-negative"
        )));
    }
    u32::try_from(value).map_err(|_| PyValueError::new_err(format!("{name} is too large")))
}

/// Validate a maximum interval, which must be at least one day.
fn validated_maximum_interval(value: i64) -> PyResult<u32> {
    if value < 1 {
        return Err(PyValueError::new_err(
            "maximum_interval must be at least one day",
        ));
    }
    u32::try_from(value).map_err(|_| PyValueError::new_err("maximum_interval is too large"))
}

/// Validate a scheduler configuration.
///
/// Raises `ValueError` whose message starts with
/// `"One or more parameters are out of bounds:\n"` followed by one line per
/// offending weight, exactly like `py-fsrs 6.3.2`. The Python adapter maps that
/// to `InvalidSchedulerConfig`.
#[pyfunction]
#[pyo3(signature = (weights, desired_retention, learning_steps_us, relearning_steps_us, maximum_interval))]
fn validate_config(
    py: Python<'_>,
    weights: Vec<f64>,
    desired_retention: f64,
    learning_steps_us: Vec<i64>,
    relearning_steps_us: Vec<i64>,
    maximum_interval: u32,
) -> PyResult<()> {
    let weights = weights_array(&weights)?;
    check_weights(py, &weights)?;

    let params = SchedulerParams::new(
        weights,
        desired_retention,
        learning_steps_us,
        relearning_steps_us,
        maximum_interval,
        // `validate_config` never reviews, so fuzzing is irrelevant here.
        false,
    );
    params
        .validate()
        .map_err(|error| PyValueError::new_err(error.to_string()))
}

/// Advance a card by one review.
///
/// `state` is the domain state (0 = new, 1 = learning, 2 = review,
/// 3 = relearning). Returns `(state, step, stability, difficulty,
/// interval_micros)`; the last element is the raw interval in microseconds, so
/// no timezone or `timedelta` arithmetic happens in Rust.
///
/// `fuzz_draw` makes fuzzing reproducible: `None` uses the crate RNG,
/// a float in `[0, 1)` is used verbatim.
#[pyfunction]
#[pyo3(signature = (state, step, stability, difficulty, rating, elapsed_engine_days, weights, desired_retention, learning_steps_us, relearning_steps_us, maximum_interval, enable_fuzzing, fuzz_draw=None))]
#[allow(clippy::too_many_arguments)]
fn review(
    py: Python<'_>,
    state: u8,
    step: Option<u32>,
    stability: Option<f64>,
    difficulty: Option<f64>,
    rating: u8,
    elapsed_engine_days: u32,
    weights: [f64; WEIGHT_COUNT],
    desired_retention: f64,
    learning_steps_us: Vec<i64>,
    relearning_steps_us: Vec<i64>,
    maximum_interval: u32,
    enable_fuzzing: bool,
    fuzz_draw: Option<f64>,
) -> PyResult<(u8, Option<u32>, f64, f64, i64)> {
    // `py-fsrs` validates the weights when the `Scheduler` is constructed, and
    // the previous adapter constructed one per review, so a bad vector has
    // always surfaced from `review` too.
    check_weights(py, &weights)?;

    let params = SchedulerParams::new(
        weights,
        desired_retention,
        learning_steps_us,
        relearning_steps_us,
        maximum_interval,
        enable_fuzzing,
    );

    run_review(
        &params,
        state,
        step,
        stability,
        difficulty,
        rating,
        elapsed_engine_days,
        enable_fuzzing,
        fuzz_draw,
    )
}

/// Run one review against a prevalidated parameter set.
#[allow(clippy::too_many_arguments)]
fn run_review(
    params: &SchedulerParams,
    state: u8,
    step: Option<u32>,
    stability: Option<f64>,
    difficulty: Option<f64>,
    rating: u8,
    elapsed_engine_days: u32,
    enable_fuzzing: bool,
    fuzz_draw: Option<f64>,
) -> PyResult<(u8, Option<u32>, f64, f64, i64)> {
    let card = CardState {
        state: SchedState::from_u8(state).map_err(invalid_input)?,
        step,
        memory: MemoryState {
            stability,
            difficulty,
        },
    };
    let input = ReviewInput {
        card,
        rating: Rating::from_u8(rating).map_err(invalid_input)?,
        elapsed_engine_days,
        fuzz_draw,
    };

    let result =
        scheduler::review_with_fuzzing(&input, params, enable_fuzzing).map_err(invalid_input)?;
    Ok((
        result.state.as_u8(),
        result.step,
        result.stability,
        result.difficulty,
        result.interval_micros,
    ))
}

/// `(rating, state, step, stability, difficulty, interval_micros)`.
type PreviewRow = (u8, u8, Option<u32>, f64, f64, i64);

/// Prevalidated scheduler parameters for the Python adapter.
///
/// Constructing this class validates the weights and configuration once. Its
/// `review`, `preview` and `retrievability` methods then reuse the cached
/// decay/factor values and step lists instead of re-extracting them from Python
/// on every call.
#[pyclass]
struct NativeScheduler {
    params: SchedulerParams,
}

#[pymethods]
impl NativeScheduler {
    #[new]
    #[pyo3(signature = (weights, desired_retention, learning_steps_us, relearning_steps_us, maximum_interval, enable_fuzzing))]
    #[allow(clippy::too_many_arguments)]
    fn new(
        py: Python<'_>,
        weights: Vec<f64>,
        desired_retention: f64,
        learning_steps_us: Vec<i64>,
        relearning_steps_us: Vec<i64>,
        maximum_interval: u32,
        enable_fuzzing: bool,
    ) -> PyResult<Self> {
        let weights = weights_array(&weights)?;
        check_weights(py, &weights)?;
        let params = SchedulerParams::new(
            weights,
            desired_retention,
            learning_steps_us,
            relearning_steps_us,
            maximum_interval,
            enable_fuzzing,
        );
        params
            .validate()
            .map_err(|error| PyValueError::new_err(error.to_string()))?;
        Ok(Self { params })
    }

    #[pyo3(signature = (state, step, stability, difficulty, rating, elapsed_engine_days, enable_fuzzing, fuzz_draw=None))]
    #[allow(clippy::too_many_arguments)]
    fn review(
        &self,
        state: u8,
        step: Option<u32>,
        stability: Option<f64>,
        difficulty: Option<f64>,
        rating: u8,
        elapsed_engine_days: u32,
        enable_fuzzing: bool,
        fuzz_draw: Option<f64>,
    ) -> PyResult<(u8, Option<u32>, f64, f64, i64)> {
        run_review(
            &self.params,
            state,
            step,
            stability,
            difficulty,
            rating,
            elapsed_engine_days,
            enable_fuzzing,
            fuzz_draw,
        )
    }

    #[pyo3(signature = (stability, elapsed_engine_days))]
    fn retrievability(&self, stability: Option<f64>, elapsed_engine_days: u32) -> f64 {
        memory::retrievability(&self.params, stability, elapsed_engine_days)
    }

    /// Retrievability after raw `seconds_elapsed`, using fractional days.
    #[pyo3(signature = (stability, seconds_elapsed))]
    fn retrievability_seconds(
        &self,
        stability: Option<f64>,
        seconds_elapsed: i64,
    ) -> PyResult<f64> {
        let seconds = day_count(seconds_elapsed, "seconds_elapsed")?;
        Ok(memory::retrievability_seconds(
            &self.params,
            stability,
            seconds,
        ))
    }

    #[pyo3(signature = (state, step, stability, difficulty, elapsed_engine_days))]
    fn preview(
        &self,
        state: u8,
        step: Option<u32>,
        stability: Option<f64>,
        difficulty: Option<f64>,
        elapsed_engine_days: u32,
    ) -> PyResult<Vec<PreviewRow>> {
        let mut rows = Vec::with_capacity(4);
        for rating in Rating::ALL {
            let (state_after, step_after, stability_after, difficulty_after, interval_micros) =
                run_review(
                    &self.params,
                    state,
                    step,
                    stability,
                    difficulty,
                    rating.as_u8(),
                    elapsed_engine_days,
                    false,
                    None,
                )?;
            rows.push((
                rating.as_u8(),
                state_after,
                step_after,
                stability_after,
                difficulty_after,
                interval_micros,
            ));
        }
        Ok(rows)
    }
}

/// Map a core error onto the Python exception the reference would have raised.
fn invalid_input(error: FsrsError) -> PyErr {
    PyValueError::new_err(error.to_string())
}

/// Map an optimizer error onto the reference adapter's exception.
///
/// The reference raises `InsufficientReviewHistory(message)` with a bare message,
/// which the Phase 4 service turns into
/// `InsufficientReviewHistory(f"{message}")`. Carrying the message unchanged here
/// (rather than the `"optimizer failed: "` rendering used for internal logging)
/// is what keeps that text byte-identical. A genuine `fsrs` failure keeps its own
/// rendering, because there is no reference string to match.
fn optimizer_error(error: FsrsError) -> PyErr {
    match error {
        FsrsError::Optimizer(message) => PyValueError::new_err(message),
        other => invalid_input(other),
    }
}

/// Retrievability of a card after `elapsed_engine_days` days.
///
/// Returns `0.0` when `stability` is `None` (a never-reviewed card).
#[pyfunction]
#[pyo3(signature = (weights, desired_retention, stability, elapsed_engine_days))]
fn retrievability(
    py: Python<'_>,
    weights: [f64; WEIGHT_COUNT],
    desired_retention: f64,
    stability: Option<f64>,
    elapsed_engine_days: u32,
) -> PyResult<f64> {
    check_weights(py, &weights)?;
    let params = SchedulerParams::new(
        weights,
        desired_retention,
        // Retrievability reads only `DECAY` and `FACTOR` (from `w[20]`), so the
        // step lists and the interval cap are unreachable; the values below are
        // placeholders that no code path consults.
        Vec::new(),
        Vec::new(),
        u32::MAX,
        false,
    );
    Ok(memory::retrievability(
        &params,
        stability,
        elapsed_engine_days,
    ))
}

/// Retrievability of a card after `seconds_elapsed` raw wall-clock seconds.
///
/// Uses the same FSRS-6 curve with fractional days (`seconds_elapsed /
/// 86400.0`). This bypasses the study-calendar clamp applied by the Python
/// layer. Returns `0.0` when `stability` is `None` (a never-reviewed card).
#[pyfunction]
#[pyo3(signature = (weights, desired_retention, stability, seconds_elapsed))]
fn retrievability_seconds(
    py: Python<'_>,
    weights: [f64; WEIGHT_COUNT],
    desired_retention: f64,
    stability: Option<f64>,
    seconds_elapsed: i64,
) -> PyResult<f64> {
    check_weights(py, &weights)?;
    let seconds = day_count(seconds_elapsed, "seconds_elapsed")?;
    let params = SchedulerParams::new(
        weights,
        desired_retention,
        // Retrievability reads only `DECAY` and `FACTOR` (from `w[20]`), so the
        // step lists and the interval cap are unreachable; the values below are
        // placeholders that no code path consults.
        Vec::new(),
        Vec::new(),
        u32::MAX,
        false,
    );
    Ok(memory::retrievability_seconds(&params, stability, seconds))
}

/// Fit a 21-element parameter vector from per-card `(rating, delta_t)` sequences.
///
/// `sequences` is one entry per card, each an already-sorted `(rating, delta_t)`
/// list. The current parameter vector is deliberately *not* an input: the
/// reference binding ignores it (trap T6).
///
/// The returned floats are the `f32` values produced by the `fsrs` crate,
/// widened to Python `float` losslessly.
///
/// The three reference guards are applied: too few reviews, no positive gap and a
/// non-21-length result all raise `ValueError` with the adapter's exact message.
#[pyfunction]
#[pyo3(signature = (sequences, enable_short_term=true, num_relearning_steps=None))]
fn compute_parameters(
    sequences: Vec<Vec<(u8, u32)>>,
    enable_short_term: bool,
    num_relearning_steps: Option<usize>,
) -> PyResult<Vec<f64>> {
    let parameters =
        optimizer::optimize_parameters(&sequences, enable_short_term, num_relearning_steps)
            .map_err(optimizer_error)?;
    // `f32 -> f64` is exact, so this widening loses nothing.
    Ok(parameters.into_iter().map(f64::from).collect())
}

/// Inclusive `(low, high)` fuzz bounds for an interval, in days.
#[pyfunction]
#[pyo3(signature = (interval_days, maximum_interval))]
fn fuzz_range(interval_days: i64, maximum_interval: u32) -> PyResult<(i64, i64)> {
    Ok(fuzz::fuzz_range(interval_days, maximum_interval))
}

/// Next interval for an explicit retention and negative decay (`-w[20]`).
#[pyfunction]
#[pyo3(signature = (stability, desired_retention, decay, maximum_interval))]
fn next_interval(
    stability: f64,
    desired_retention: f64,
    decay: f64,
    maximum_interval: i64,
) -> PyResult<u32> {
    require_positive_finite(stability, "stability")?;
    require_retention(desired_retention)?;
    require_decay(decay)?;
    let maximum = validated_maximum_interval(maximum_interval)?;
    Ok(memory::next_interval_with_decay(
        stability,
        desired_retention,
        decay,
        maximum,
    ))
}

/// Retrievability after `elapsed_days` for an explicit negative decay.
#[pyfunction]
#[pyo3(signature = (stability, elapsed_days, decay))]
fn retrievability_at(stability: f64, elapsed_days: i64, decay: f64) -> PyResult<f64> {
    require_positive_finite(stability, "stability")?;
    require_decay(decay)?;
    let elapsed = day_count(elapsed_days, "elapsed_days")?;
    Ok(memory::retrievability_at(stability, elapsed, decay))
}

/// Retrievability after raw `seconds_elapsed` for an explicit negative decay.
///
/// The seconds-resolution sibling of `retrievability_at`; elapsed time is raw
/// wall-clock seconds, not study-calendar engine days.
#[pyfunction]
#[pyo3(signature = (stability, seconds_elapsed, decay))]
fn retrievability_at_seconds(stability: f64, seconds_elapsed: i64, decay: f64) -> PyResult<f64> {
    require_positive_finite(stability, "stability")?;
    require_decay(decay)?;
    let seconds = day_count(seconds_elapsed, "seconds_elapsed")?;
    Ok(memory::retrievability_at_seconds(stability, seconds, decay))
}

/// FSRS Helper fuzz bounds, including the previous-interval lower bound.
#[pyfunction]
#[pyo3(signature = (interval_days, last_interval_days, maximum_interval))]
fn fuzz_bounds(
    interval_days: i64,
    last_interval_days: i64,
    maximum_interval: i64,
) -> PyResult<(i64, i64)> {
    let interval = day_count(interval_days, "interval_days")?;
    let last_interval = day_count(last_interval_days, "last_interval_days")?;
    let maximum = validated_maximum_interval(maximum_interval)?;
    Ok(fuzz::fuzz_bounds(
        i64::from(interval),
        i64::from(last_interval),
        maximum,
    ))
}

/// Evaluate the "optimization is due" policy.
///
/// Returns `{"review_count", "card_count", "can_optimize", "recommended",
/// "is_due", "reviews_since_last", "next_due_at_review_count"}`.
#[pyfunction]
#[pyo3(signature = (review_count, card_count, last_optimized_at_review_count=None, last_optimized_days_ago=None))]
fn optimization_status<'py>(
    py: Python<'py>,
    review_count: u32,
    card_count: u32,
    last_optimized_at_review_count: Option<u32>,
    last_optimized_days_ago: Option<i64>,
) -> PyResult<Bound<'py, PyDict>> {
    let status = policy::optimization_status(
        review_count,
        card_count,
        last_optimized_at_review_count,
        last_optimized_days_ago,
    );

    let dict = PyDict::new(py);
    dict.set_item("review_count", status.review_count)?;
    dict.set_item("card_count", status.card_count)?;
    dict.set_item("can_optimize", status.can_optimize)?;
    dict.set_item("recommended", status.recommended)?;
    dict.set_item("is_due", status.is_due)?;
    dict.set_item("reviews_since_last", status.reviews_since_last)?;
    dict.set_item("next_due_at_review_count", status.next_due_at_review_count)?;
    Ok(dict)
}

/// Build the optimizer training items from per-card `(rating, delta_t)`
/// sequences.
///
/// Each returned item is its own `[(rating, delta_t), ...]` list, in the order
/// the `fsrs` crate expects. Exposing the structure (rather than opaque Rust
/// objects) is what lets the parity suite compare item construction exactly.
#[pyfunction]
#[pyo3(signature = (sequences))]
fn build_items(sequences: Vec<Vec<(u8, u32)>>) -> PyResult<Vec<Vec<(u8, u32)>>> {
    let items = optimizer::build_items(&sequences).map_err(optimizer_error)?;
    Ok(items
        .into_iter()
        .map(|item| {
            item.reviews
                .into_iter()
                .map(|review| {
                    // Ratings enter as `u8`, so the widening into `fsrs` is
                    // reversible; a fitter never invents a rating.
                    (review.rating as u8, review.delta_t)
                })
                .collect()
        })
        .collect())
}

// --------------------------------------------------------------------------- //
// Simulation
// --------------------------------------------------------------------------- //

fn missing_key(key: &str) -> PyErr {
    PyValueError::new_err(format!("simulation config is missing {key:?}"))
}

fn required<'py, T>(dict: &Bound<'py, PyDict>, key: &str) -> PyResult<T>
where
    T: for<'a> FromPyObject<'a, 'py, Error = PyErr>,
{
    match dict.get_item(key)? {
        Some(value) => value.extract(),
        None => Err(missing_key(key)),
    }
}

fn optional<'py, T>(dict: &Bound<'py, PyDict>, key: &str) -> PyResult<Option<T>>
where
    T: for<'a> FromPyObject<'a, 'py, Error = PyErr>,
{
    match dict.get_item(key)? {
        None => Ok(None),
        Some(value) if value.is_none() => Ok(None),
        Some(value) => Ok(Some(value.extract()?)),
    }
}

fn fixed4(values: Vec<f64>, name: &str) -> PyResult<[f32; 4]> {
    let array: [f64; 4] = values
        .try_into()
        .map_err(|_| PyValueError::new_err(format!("{name} must have 4 values")))?;
    Ok(array.map(|value| value as f32))
}

fn fixed3(values: Vec<f64>, name: &str) -> PyResult<[f32; 3]> {
    let array: [f64; 3] = values
        .try_into()
        .map_err(|_| PyValueError::new_err(format!("{name} must have 3 values")))?;
    Ok(array.map(|value| value as f32))
}

fn matrix3x4(values: Vec<Vec<f64>>, name: &str) -> PyResult<[[f32; 4]; 3]> {
    let rows: Vec<[f32; 4]> = values
        .into_iter()
        .enumerate()
        .map(|(index, row)| fixed4(row, &format!("{name}[{index}]")))
        .collect::<PyResult<Vec<_>>>()?;
    rows.try_into()
        .map_err(|_| PyValueError::new_err(format!("{name} must have 3 rows")))
}

fn profile_and_limits(
    config: &Bound<'_, PyDict>,
) -> PyResult<(SimulationProfile, SimulationLimits)> {
    let profile = SimulationProfile {
        first_rating_prob: fixed4(required(config, "first_rating_prob")?, "first_rating_prob")?,
        review_rating_prob: fixed3(
            required(config, "review_rating_prob")?,
            "review_rating_prob",
        )?,
        learning_step_transitions: matrix3x4(
            required(config, "learning_step_transitions")?,
            "learning_step_transitions",
        )?,
        relearning_step_transitions: matrix3x4(
            required(config, "relearning_step_transitions")?,
            "relearning_step_transitions",
        )?,
        state_rating_costs: matrix3x4(
            required(config, "state_rating_costs")?,
            "state_rating_costs",
        )?,
        learning_step_count: required(config, "learning_step_count")?,
        relearning_step_count: required(config, "relearning_step_count")?,
    };
    let limits = SimulationLimits {
        deck_size: required(config, "deck_size")?,
        learn_span_days: required(config, "learn_span_days")?,
        max_cost_per_day_seconds: required::<f64>(config, "max_cost_per_day_seconds")? as f32,
        maximum_interval_days: required::<f64>(config, "maximum_interval_days")? as f32,
        learn_limit_per_day: optional(config, "learn_limit_per_day")?,
        review_limit_per_day: optional(config, "review_limit_per_day")?,
        new_cards_ignore_review_limit: required(config, "new_cards_ignore_review_limit")?,
        suspend_after_lapses: optional(config, "suspend_after_lapses")?,
    };
    Ok((profile, limits))
}

fn card_from_dict(card: &Bound<'_, PyDict>) -> PyResult<SimulatedCard> {
    Ok(SimulatedCard {
        stability: required::<f64>(card, "stability")? as f32,
        difficulty: required::<f64>(card, "difficulty")? as f32,
        last_date: required::<f64>(card, "last_date")? as f32,
        due: required::<f64>(card, "due")? as f32,
        interval: required::<f64>(card, "interval")? as f32,
        lapses: required(card, "lapses")?,
        desired_retention: required::<f64>(card, "desired_retention")? as f32,
    })
}

fn cards_from(py_cards: Option<&[Bound<'_, PyDict>]>) -> PyResult<Vec<SimulatedCard>> {
    match py_cards {
        None => Ok(Vec::new()),
        Some(cards) => cards.iter().map(card_from_dict).collect(),
    }
}

fn weights_f32(weights: &[f64]) -> Vec<f32> {
    weights.iter().map(|value| *value as f32).collect()
}

fn simulation_py_error(error: FsrsError) -> PyErr {
    match error {
        FsrsError::Simulation(message) => PyValueError::new_err(message),
        other => invalid_input(other),
    }
}

/// Run the upstream aggregate simulator.
#[pyfunction]
#[pyo3(signature = (config, weights, desired_retention, seed=None, existing_cards=None))]
fn simulate<'py>(
    py: Python<'py>,
    config: &Bound<'py, PyDict>,
    weights: Vec<f64>,
    desired_retention: f64,
    seed: Option<u64>,
    existing_cards: Option<Vec<Bound<'py, PyDict>>>,
) -> PyResult<Bound<'py, PyDict>> {
    let (profile, limits) = profile_and_limits(config)?;
    let cards = match &existing_cards {
        Some(cards) => cards_from(Some(cards.as_slice()))?,
        None => Vec::new(),
    };
    let series = fsrs_full_core::simulation::simulate(
        &weights_f32(&weights),
        desired_retention as f32,
        &profile,
        &limits,
        seed,
        &cards,
    )
    .map_err(simulation_py_error)?;

    let dict = PyDict::new(py);
    dict.set_item(
        "memorized_per_day",
        series
            .days
            .iter()
            .map(|day| f64::from(day.memorized))
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "review_per_day",
        series
            .days
            .iter()
            .map(|day| day.reviews as u64)
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "learn_per_day",
        series
            .days
            .iter()
            .map(|day| day.learn as u64)
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "new_introduced_per_day",
        series
            .days
            .iter()
            .map(|day| day.new_introduced as u64)
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "introduced_per_day",
        series
            .days
            .iter()
            .map(|day| day.introduced_total as u64)
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "cost_per_day",
        series
            .days
            .iter()
            .map(|day| f64::from(day.seconds))
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "correct_per_day",
        series
            .days
            .iter()
            .map(|day| day.correct as u64)
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "average_desired_retention",
        series.average_desired_retention.map(f64::from),
    )?;

    let cards = PyList::empty(py);
    for card in &series.cards {
        let item = PyDict::new(py);
        item.set_item("stability", f64::from(card.stability))?;
        item.set_item("difficulty", f64::from(card.difficulty))?;
        item.set_item("last_date", f64::from(card.last_date))?;
        item.set_item("due", f64::from(card.due))?;
        item.set_item("interval", f64::from(card.interval))?;
        item.set_item("lapses", card.lapses)?;
        item.set_item("desired_retention", f64::from(card.desired_retention))?;
        cards.append(item)?;
    }
    dict.set_item("cards", cards)?;
    Ok(dict)
}

/// Deterministic expected workload in seconds over the horizon.
#[pyfunction]
#[pyo3(signature = (config, weights, desired_retention, existing_cards=None))]
fn expected_workload(
    config: &Bound<'_, PyDict>,
    weights: Vec<f64>,
    desired_retention: f64,
    existing_cards: Option<Vec<Bound<'_, PyDict>>>,
) -> PyResult<f64> {
    let (profile, limits) = profile_and_limits(config)?;
    let cards = match &existing_cards {
        Some(cards) => cards_from(Some(cards.as_slice()))?,
        None => Vec::new(),
    };
    let value = fsrs_full_core::simulation::expected_workload_seconds(
        &weights_f32(&weights),
        desired_retention as f32,
        &profile,
        &limits,
        &cards,
    )
    .map_err(simulation_py_error)?;
    Ok(f64::from(value))
}

/// Unconstrained Brent search for the efficient retention.
#[pyfunction]
#[pyo3(signature = (config, weights, existing_cards=None))]
fn optimal_retention(
    config: &Bound<'_, PyDict>,
    weights: Vec<f64>,
    existing_cards: Option<Vec<Bound<'_, PyDict>>>,
) -> PyResult<f64> {
    let (profile, limits) = profile_and_limits(config)?;
    let cards = match &existing_cards {
        Some(cards) => cards_from(Some(cards.as_slice()))?,
        None => Vec::new(),
    };
    let value = fsrs_full_core::simulation::optimal_retention(
        &weights_f32(&weights),
        &profile,
        &limits,
        &cards,
    )
    .map_err(simulation_py_error)?;
    Ok(f64::from(value))
}

/// Calibrate a learner profile from review logs.
#[pyfunction]
#[pyo3(signature = (revlogs, day_cutoff_seconds, smooth=true))]
fn extract_simulator_config<'py>(
    py: Python<'py>,
    revlogs: Vec<Bound<'py, PyDict>>,
    day_cutoff_seconds: i64,
    smooth: bool,
) -> PyResult<Bound<'py, PyDict>> {
    let inputs: PyResult<Vec<RevlogInput>> = revlogs
        .iter()
        .map(|entry| {
            Ok(RevlogInput {
                id_ms: required(entry, "id_ms")?,
                card_id: required(entry, "card_id")?,
                button_chosen: required(entry, "button_chosen")?,
                review_kind: required(entry, "review_kind")?,
                taken_millis: required(entry, "taken_millis")?,
            })
        })
        .collect();
    let profile = fsrs_full_core::simulation::extract_profile(&inputs?, day_cutoff_seconds, smooth);
    let dict = PyDict::new(py);
    dict.set_item(
        "first_rating_prob",
        profile
            .first_rating_prob
            .iter()
            .map(|value| f64::from(*value))
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "review_rating_prob",
        profile
            .review_rating_prob
            .iter()
            .map(|value| f64::from(*value))
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "learning_step_transitions",
        profile
            .learning_step_transitions
            .iter()
            .map(|row| {
                row.iter()
                    .map(|value| f64::from(*value))
                    .collect::<Vec<_>>()
            })
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "relearning_step_transitions",
        profile
            .relearning_step_transitions
            .iter()
            .map(|row| {
                row.iter()
                    .map(|value| f64::from(*value))
                    .collect::<Vec<_>>()
            })
            .collect::<Vec<_>>(),
    )?;
    dict.set_item(
        "state_rating_costs",
        profile
            .state_rating_costs
            .iter()
            .map(|row| {
                row.iter()
                    .map(|value| f64::from(*value))
                    .collect::<Vec<_>>()
            })
            .collect::<Vec<_>>(),
    )?;
    dict.set_item("learning_step_count", profile.learning_step_count as u64)?;
    dict.set_item(
        "relearning_step_count",
        profile.relearning_step_count as u64,
    )?;
    Ok(dict)
}

/// FSRS-6 core, implemented in Rust.
///
/// Scheduler and parameter optimizer for the `fsrs-full` distribution. Elapsed
/// time is always passed in explicitly: this module never sees a timezone, a
/// `datetime` or a database row.
#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(validate_config, m)?)?;
    m.add_function(wrap_pyfunction!(review, m)?)?;
    m.add_function(wrap_pyfunction!(retrievability, m)?)?;
    m.add_function(wrap_pyfunction!(retrievability_seconds, m)?)?;
    m.add_function(wrap_pyfunction!(compute_parameters, m)?)?;
    m.add_function(wrap_pyfunction!(fuzz_range, m)?)?;
    m.add_function(wrap_pyfunction!(next_interval, m)?)?;
    m.add_function(wrap_pyfunction!(retrievability_at, m)?)?;
    m.add_function(wrap_pyfunction!(retrievability_at_seconds, m)?)?;
    m.add_function(wrap_pyfunction!(fuzz_bounds, m)?)?;
    m.add_function(wrap_pyfunction!(optimization_status, m)?)?;
    m.add_function(wrap_pyfunction!(build_items, m)?)?;
    m.add_function(wrap_pyfunction!(simulate, m)?)?;
    m.add_function(wrap_pyfunction!(expected_workload, m)?)?;
    m.add_function(wrap_pyfunction!(optimal_retention, m)?)?;
    m.add_function(wrap_pyfunction!(extract_simulator_config, m)?)?;
    m.add_class::<NativeScheduler>()?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
