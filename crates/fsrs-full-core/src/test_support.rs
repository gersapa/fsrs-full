//! Shared fixtures for the crate's unit tests.
//!
//! Kept behind `#[cfg(test)]` so nothing here reaches a release build.

use crate::params::{SchedulerParams, WEIGHT_COUNT};
use crate::types::{CardState, MemoryState, SchedState};

/// `py-fsrs 6.3.2`'s `DEFAULT_PARAMETERS`, verbatim.
pub const DEFAULT_WEIGHTS: [f64; WEIGHT_COUNT] = [
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796, 1.4835,
    0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
];

/// One minute in microseconds.
pub const MINUTE_US: i64 = 60 * 1_000_000;

/// A scheduler with the reference defaults: 1 min / 10 min learning steps,
/// 10 min relearning, retention 0.9, no fuzzing (so tests are deterministic).
pub fn default_params() -> SchedulerParams {
    SchedulerParams {
        weights: DEFAULT_WEIGHTS,
        desired_retention: 0.9,
        learning_steps_us: vec![MINUTE_US, 10 * MINUTE_US],
        relearning_steps_us: vec![10 * MINUTE_US],
        maximum_interval: 36_500,
        enable_fuzzing: false,
    }
}

/// The default scheduler with custom step lists.
pub fn params_with_steps(learning: &[i64], relearning: &[i64]) -> SchedulerParams {
    SchedulerParams {
        learning_steps_us: learning.to_vec(),
        relearning_steps_us: relearning.to_vec(),
        ..default_params()
    }
}

/// Build a card state in one line.
pub fn card(
    state: SchedState,
    step: Option<u32>,
    stability: Option<f64>,
    difficulty: Option<f64>,
) -> CardState {
    CardState {
        state,
        step,
        memory: MemoryState {
            stability,
            difficulty,
        },
    }
}
