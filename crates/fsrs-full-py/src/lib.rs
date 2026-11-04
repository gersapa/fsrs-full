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
use pyo3::types::{PyDict, PyFloat, PyModule};

use fsrs_full_core::fuzz;
use fsrs_full_core::memory;
use fsrs_full_core::optimizer;
use fsrs_full_core::params::{bound_violations, SchedulerParams, WEIGHT_COUNT};
use fsrs_full_core::policy;
use fsrs_full_core::scheduler;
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

    let params = SchedulerParams {
        weights,
        desired_retention,
        learning_steps_us,
        relearning_steps_us,
        maximum_interval,
        // `validate_config` never reviews, so fuzzing is irrelevant here.
        enable_fuzzing: false,
    };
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
    let params = SchedulerParams {
        weights,
        desired_retention,
        learning_steps_us,
        relearning_steps_us,
        maximum_interval,
        enable_fuzzing,
    };

    let result = scheduler::review(&input, &params).map_err(invalid_input)?;
    Ok((
        result.state.as_u8(),
        result.step,
        result.stability,
        result.difficulty,
        result.interval_micros,
    ))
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
    let params = SchedulerParams {
        weights,
        desired_retention,
        // Retrievability reads only `DECAY` and `FACTOR` (from `w[20]`), so the
        // step lists and the interval cap are unreachable; the values below are
        // placeholders that no code path consults.
        learning_steps_us: Vec::new(),
        relearning_steps_us: Vec::new(),
        maximum_interval: u32::MAX,
        enable_fuzzing: false,
    };
    Ok(memory::retrievability(
        &params,
        stability,
        elapsed_engine_days,
    ))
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
    m.add_function(wrap_pyfunction!(compute_parameters, m)?)?;
    m.add_function(wrap_pyfunction!(fuzz_range, m)?)?;
    m.add_function(wrap_pyfunction!(optimization_status, m)?)?;
    m.add_function(wrap_pyfunction!(build_items, m)?)?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
