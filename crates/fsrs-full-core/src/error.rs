//! Error types shared by the scheduler, the fuzzer and the optimizer.

use thiserror::Error;

/// Everything that can go wrong inside the FSRS Full core.
///
/// The variants are deliberately coarse: the PyO3 layer is responsible for
/// translating them into the exact Python exception types and message shapes
/// that `py-fsrs 6.3.2` produces, so the Rust side only has to be
/// *semantically* faithful.
#[derive(Debug, Clone, PartialEq, Error)]
pub enum FsrsError {
    /// A weight fell outside `LOWER`/`UPPER`.
    ///
    /// `index` is the weight index (`0..21`), `value` the offending value and
    /// `lower`/`upper` the inclusive bounds it violated.
    #[error("parameter w[{index}] = {value} is out of bounds [{lower}, {upper}]")]
    OutOfBounds {
        /// Index into the 21-element weight vector.
        index: usize,
        /// The rejected value.
        value: f64,
        /// Inclusive lower bound for that index.
        lower: f64,
        /// Inclusive upper bound for that index.
        upper: f64,
    },

    /// `desired_retention` was outside the open interval `(0, 1)`.
    #[error("desired retention must be strictly between 0 and 1")]
    InvalidRetention,

    /// A learning or relearning step was negative or not strictly increasing.
    #[error("learning and relearning steps must be non-negative and strictly increasing")]
    InvalidSteps,

    /// `maximum_interval` was zero.
    #[error("maximum interval must be greater than zero")]
    InvalidMaximumInterval,

    /// The `(state, step)` pair, or the rating, is not a legal card state.
    #[error("invalid scheduler state, step or rating")]
    InvalidState,

    /// The `fsrs` training crate rejected the corpus or reported a failure.
    #[error("optimizer failed: {0}")]
    Optimizer(String),

    /// The upstream simulator rejected the input or reported a failure.
    #[error("simulation failed: {0}")]
    Simulation(String),
}

impl FsrsError {
    /// A stable, machine-readable identifier for the error kind.
    ///
    /// Used by the Python layer to pick the exception class without parsing the
    /// human-readable message.
    pub fn kind(&self) -> &'static str {
        match self {
            FsrsError::OutOfBounds { .. } => "out_of_bounds",
            FsrsError::InvalidRetention => "invalid_retention",
            FsrsError::InvalidSteps => "invalid_steps",
            FsrsError::InvalidMaximumInterval => "invalid_maximum_interval",
            FsrsError::InvalidState => "invalid_state",
            FsrsError::Optimizer(_) => "optimizer",
            FsrsError::Simulation(_) => "simulation",
        }
    }
}

/// Convenience alias used throughout the crate.
pub type FsrsResult<T> = Result<T, FsrsError>;
