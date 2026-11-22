//! Scheduler configuration, the FSRS-6 parameter bounds table, and the two
//! derived constants `DECAY` / `FACTOR`.
//!
//! The bounds below are copied verbatim from `py-fsrs 6.3.2` (`fsrs/parameters.py`)
//! and must not be re-derived: they are part of the observable contract because
//! `validate_config` reproduces its error message.

use crate::error::{FsrsError, FsrsResult};

/// Number of FSRS-6 weights (`w[0]` ..= `w[20]`).
pub const WEIGHT_COUNT: usize = 21;

/// Smallest permitted stability, in days (`STABILITY_MIN`).
pub const STABILITY_MIN: f64 = 0.001;

/// Largest permitted *initial* stability, in days (`INITIAL_STABILITY_MAX`).
pub const INITIAL_STABILITY_MAX: f64 = 100.0;

/// Lowest permitted difficulty (`MIN_DIFFICULTY`).
pub const MIN_DIFFICULTY: f64 = 1.0;

/// Highest permitted difficulty (`MAX_DIFFICULTY`).
pub const MAX_DIFFICULTY: f64 = 10.0;

/// Inclusive lower bound for each of the 21 weights.
pub const LOWER: [f64; WEIGHT_COUNT] = [
    0.001, 0.001, 0.001, 0.001, 1.0, 0.001, 0.001, 0.001, 0.0, 0.0, 0.001, 0.001, 0.001, 0.001,
    0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.1,
];

/// Inclusive upper bound for each of the 21 weights.
pub const UPPER: [f64; WEIGHT_COUNT] = [
    100.0, 100.0, 100.0, 100.0, 10.0, 4.0, 4.0, 0.75, 4.5, 0.8, 3.5, 5.0, 0.25, 0.9, 4.0, 1.0, 6.0,
    2.0, 2.0, 0.8, 0.8,
];

/// Fuzz ranges as `(start, end, factor)` triples.
///
/// The fuzz delta of an interval is `1 + Σ factor * max(min(ivl, end) - start, 0)`,
/// evaluated with `end = +inf` for the last row.
pub const FUZZ_RANGES: [(f64, f64, f64); 3] = [
    (2.5, 7.0, 0.15),
    (7.0, 20.0, 0.10),
    (20.0, f64::INFINITY, 0.05),
];

/// The reference's `Scheduler._DECAY`: `-w[20]`.
///
/// `py-fsrs` computes this once in `Scheduler.__init__`; it is a pure function of
/// `w[20]`, so recomputing it is bit-identical, only slower.
pub fn decay(weights: &[f64; WEIGHT_COUNT]) -> f64 {
    -weights[20]
}

/// The reference's `Scheduler._FACTOR`: `0.9 ** (1 / DECAY) - 1`.
///
/// Extracted so planning primitives that take an explicit decay use the same
/// expression as the preset-derived path.
pub fn factor_for_decay(decay: f64) -> f64 {
    0.9_f64.powf(1.0 / decay) - 1.0
}

/// The reference's `Scheduler._FACTOR`: `0.9 ** (1 / DECAY) - 1`.
pub fn factor(weights: &[f64; WEIGHT_COUNT]) -> f64 {
    factor_for_decay(decay(weights))
}

/// Everything the scheduler needs beyond the card itself.
///
/// Steps are kept in **whole microseconds** rather than `timedelta`: Python's
/// `timedelta` multiplication and division round to the nearest microsecond
/// (ties to even), so integer microseconds are the only representation that
/// reproduces `py-fsrs` exactly.
#[derive(Debug, Clone, PartialEq)]
pub struct SchedulerParams {
    /// The 21 FSRS-6 weights.
    pub weights: [f64; WEIGHT_COUNT],
    /// Target retention, strictly between 0 and 1.
    pub desired_retention: f64,
    /// Learning steps in microseconds, ascending.
    pub learning_steps_us: Vec<i64>,
    /// Relearning steps in microseconds, ascending.
    pub relearning_steps_us: Vec<i64>,
    /// Upper bound for any interval, in days.
    pub maximum_interval: u32,
    /// Whether intervals may be fuzzed. Parity runs disable fuzzing.
    pub enable_fuzzing: bool,
    /// `-w[20]`, cached so the review path never recomputes it.
    pub decay: f64,
    /// `0.9 ** (1 / decay) - 1`, cached so the review path never recomputes it.
    pub factor: f64,
    /// `initial_difficulty(Easy, clamp=False)`, cached for `next_difficulty`.
    pub initial_easy_difficulty: f64,
}

impl SchedulerParams {
    /// Build a parameter set and cache the derived decay/factor values.
    ///
    /// The caller is responsible for validating the weights and the remaining
    /// configuration with [`SchedulerParams::validate`].
    pub fn new(
        weights: [f64; WEIGHT_COUNT],
        desired_retention: f64,
        learning_steps_us: Vec<i64>,
        relearning_steps_us: Vec<i64>,
        maximum_interval: u32,
        enable_fuzzing: bool,
    ) -> Self {
        let decay = decay(&weights);
        let factor = factor_for_decay(decay);
        let exponent = weights[5] * 3.0;
        let initial_easy_difficulty = weights[4] - std::f64::consts::E.powf(exponent) + 1.0;
        Self {
            weights,
            desired_retention,
            learning_steps_us,
            relearning_steps_us,
            maximum_interval,
            enable_fuzzing,
            decay,
            factor,
            initial_easy_difficulty,
        }
    }

    /// Validate the parameter vector and the configuration.
    ///
    /// Weight bounds come first and are the only check `py-fsrs` performs
    /// (`Scheduler.__init__` -> `_validate_parameters`), so the PyO3 layer turns
    /// those into a `ValueError` whose message starts with
    /// `"One or more parameters are out of bounds:\n"`.
    ///
    /// The remaining checks (retention range, non-negative steps, a positive
    /// maximum interval) are the invariants this port needs to keep every
    /// formula well-defined. They cannot fire for a value that came through
    /// `fsrs_core.domain.config.SchedulerConfig`, which enforces the same rules
    /// in Python before the engine is ever called.
    pub fn validate(&self) -> FsrsResult<()> {
        if let Some(violation) = bound_violations(&self.weights).into_iter().next() {
            return Err(violation);
        }
        if !(self.desired_retention > 0.0 && self.desired_retention < 1.0) {
            return Err(FsrsError::InvalidRetention);
        }
        if self
            .learning_steps_us
            .iter()
            .chain(self.relearning_steps_us.iter())
            .any(|step| *step < 0)
        {
            return Err(FsrsError::InvalidSteps);
        }
        if self.maximum_interval < 1 {
            return Err(FsrsError::InvalidMaximumInterval);
        }
        Ok(())
    }

    /// `DECAY = -w[20]`.
    pub fn decay(&self) -> f64 {
        self.decay
    }

    /// `FACTOR = 0.9 ** (1 / DECAY) - 1`.
    pub fn factor(&self) -> f64 {
        self.factor
    }
}

/// Every weight that violates [`LOWER`]/[`UPPER`], in ascending index order.
///
/// Returned as [`FsrsError::OutOfBounds`] values so the caller can format one
/// line per offending parameter, like `py-fsrs` does. The comparison is written
/// exactly as the reference's `not lower_bound <= parameter <= upper_bound`, so
/// a `NaN` weight is reported (both comparisons are false) and `-0.0 == 0.0`
/// passes `w[8]`/`w[9]`/`w[14]`/`w[15]`/`w[17]`/`w[18]`/`w[19]` exactly as in
/// Python.
pub fn bound_violations(weights: &[f64; WEIGHT_COUNT]) -> Vec<FsrsError> {
    let mut violations = Vec::new();
    for (index, value) in weights.iter().copied().enumerate() {
        let lower = LOWER[index];
        let upper = UPPER[index];
        if !(lower <= value && value <= upper) {
            violations.push(FsrsError::OutOfBounds {
                index,
                value,
                lower,
                upper,
            });
        }
    }
    violations
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_support::{default_params, DEFAULT_WEIGHTS};

    #[test]
    fn default_parameters_validate() {
        assert!(default_params().validate().is_ok());
    }

    #[test]
    fn bounds_table_matches_py_fsrs() {
        // Spot-check the values that are easy to transcribe wrongly.
        assert_eq!(LOWER[0], 0.001);
        assert_eq!(LOWER[4], 1.0);
        assert_eq!(LOWER[20], 0.1);
        assert_eq!(UPPER[3], 100.0);
        assert_eq!(UPPER[7], 0.75);
        assert_eq!(UPPER[12], 0.25);
        assert_eq!(UPPER[20], 0.8);
        assert_eq!(UPPER.len(), WEIGHT_COUNT);
        assert_eq!(LOWER.len(), WEIGHT_COUNT);
    }

    #[test]
    fn out_of_bounds_is_reported_with_bounds() {
        let mut weights = DEFAULT_WEIGHTS;
        weights[3] = -1.0;
        let violations = bound_violations(&weights);
        assert_eq!(violations.len(), 1);
        match &violations[0] {
            FsrsError::OutOfBounds {
                index,
                value,
                lower,
                upper,
            } => {
                assert_eq!(*index, 3);
                assert_eq!(*value, -1.0);
                assert_eq!(*lower, 0.001);
                assert_eq!(*upper, 100.0);
            }
            other => panic!("unexpected error: {other}"),
        }
    }

    #[test]
    fn every_index_is_checked() {
        let mut weights = DEFAULT_WEIGHTS;
        for index in 0..WEIGHT_COUNT {
            weights[index] = LOWER[index] - 1.0;
            assert_eq!(bound_violations(&weights).len(), 1, "index {index}");
            weights[index] = UPPER[index] + 1.0;
            assert_eq!(bound_violations(&weights).len(), 1, "index {index}");
            weights[index] = LOWER[index];
            assert!(bound_violations(&weights).is_empty(), "index {index}");
            weights[index] = UPPER[index];
            assert!(bound_violations(&weights).is_empty(), "index {index}");
            weights[index] = DEFAULT_WEIGHTS[index];
        }
    }

    #[test]
    fn nan_weight_is_rejected() {
        let mut weights = DEFAULT_WEIGHTS;
        weights[5] = f64::NAN;
        assert_eq!(bound_violations(&weights).len(), 1);
    }

    #[test]
    fn decay_and_factor_follow_the_reference() {
        let params = default_params();
        assert_eq!(params.decay(), -0.1542);
        // 0.9 ** (1 / -0.1542) - 1
        let expected = 0.9_f64.powf(1.0 / -0.1542) - 1.0;
        assert_eq!(params.factor().to_bits(), expected.to_bits());
        assert!(params.factor() > 0.0);
    }

    #[test]
    fn factor_for_decay_matches_the_weight_derived_factor() {
        let params = default_params();
        assert_eq!(
            factor_for_decay(params.decay()).to_bits(),
            params.factor().to_bits()
        );
        for decay in [-0.1, -0.1542, -0.2, -0.5, -0.8] {
            let expected = 0.9_f64.powf(1.0 / decay) - 1.0;
            assert_eq!(factor_for_decay(decay).to_bits(), expected.to_bits());
        }
    }
}
