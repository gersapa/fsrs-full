//! # FSRS Full core
//!
//! Pure-Rust implementation of the FSRS-6 scheduling math, the card state
//! machine, interval fuzzing and the parameter optimizer.
//!
//! Nothing in this crate knows about Python, timezones, `datetime`, UUIDs or
//! databases: it accepts plain primitives and returns plain primitives. Elapsed
//! time is always passed in as a count of engine days, never re-derived from
//! timestamps, which keeps the study-day policy in one place (Python) and makes
//! every function here a pure function of its inputs.
//!
//! This crate is consumed by two front ends:
//!
//! * `fsrs-full-py` — the PyO3 module `fsrs_core._native`
//! * `fsrs-full-cli` — the batch binary `fsrs-full-cli`
//!
//! ## Status
//!
//! Phase 2 lands the scheduler: parameter validation, the FSRS-6 memory
//! formulas, the card state machine and interval fuzzing. The optimizer
//! (`optimizer.rs`, `policy.rs`) is filled in by Phase 3.

pub mod error;
pub mod fuzz;
pub mod memory;
pub mod optimizer;
pub mod params;
pub mod policy;
pub mod review;
pub mod scheduler;
pub mod simulation;
#[cfg(test)]
pub(crate) mod test_support;
pub mod types;

pub use crate::error::{FsrsError, FsrsResult};
pub use crate::params::SchedulerParams;
pub use crate::review::ReviewRecord;
pub use crate::simulation::{
    RevlogInput, SimulatedCard, SimulationDay, SimulationLimits, SimulationProfile,
    SimulationSeries,
};
pub use crate::types::{CardState, MemoryState, Rating, ReviewInput, ReviewResult, SchedState};
