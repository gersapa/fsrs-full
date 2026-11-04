//! Primitive value types that cross the Rust boundary.
//!
//! The discriminants match the Python domain enums one-for-one, so no lookup
//! table is needed when marshalling in `fsrs_core._native`.

use crate::error::{FsrsError, FsrsResult};

/// A review rating.
///
/// The discriminants are the domain `Rating` values (1..=4).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
#[repr(u8)]
pub enum Rating {
    /// Rating 1 — the card was forgotten.
    Again = 1,
    /// Rating 2 — recalled, but with serious difficulty.
    Hard = 2,
    /// Rating 3 — recalled with some hesitation.
    Good = 3,
    /// Rating 4 — recalled effortlessly.
    Easy = 4,
}

impl Rating {
    /// Every rating, in ascending order.
    pub const ALL: [Rating; 4] = [Rating::Again, Rating::Hard, Rating::Good, Rating::Easy];

    /// Convert a domain `Rating` integer into a [`Rating`].
    ///
    /// Returns [`FsrsError::InvalidState`] for anything outside `1..=4`.
    pub fn from_u8(value: u8) -> FsrsResult<Self> {
        match value {
            1 => Ok(Rating::Again),
            2 => Ok(Rating::Hard),
            3 => Ok(Rating::Good),
            4 => Ok(Rating::Easy),
            _ => Err(FsrsError::InvalidState),
        }
    }

    /// The domain `Rating` integer for this rating.
    pub fn as_u8(self) -> u8 {
        self as u8
    }
}

/// The card's scheduling state, mirroring the domain `State` enum (0..=3).
///
/// The domain `NEW` state is the same thing as `py-fsrs`' `Learning` state with
/// `step = 0` and no memory state; the mapping lives in the Python adapter, not
/// here.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Default)]
#[repr(u8)]
pub enum SchedState {
    /// Never reviewed: `py-fsrs` `Learning`, step 0, no stability/difficulty.
    #[default]
    New = 0,
    /// Learning (in learning steps).
    Learning = 1,
    /// Review (graduated).
    Review = 2,
    /// Relearning (in relearning steps after a lapse).
    Relearning = 3,
}

impl SchedState {
    /// Every state, in domain order.
    pub const ALL: [SchedState; 4] = [
        SchedState::New,
        SchedState::Learning,
        SchedState::Review,
        SchedState::Relearning,
    ];

    /// Convert a domain `State` integer into a [`SchedState`].
    ///
    /// Returns [`FsrsError::InvalidState`] for anything outside `0..=3`.
    pub fn from_u8(value: u8) -> FsrsResult<Self> {
        match value {
            0 => Ok(SchedState::New),
            1 => Ok(SchedState::Learning),
            2 => Ok(SchedState::Review),
            3 => Ok(SchedState::Relearning),
            _ => Err(FsrsError::InvalidState),
        }
    }

    /// The domain `State` integer for this state.
    pub fn as_u8(self) -> u8 {
        self as u8
    }
}

/// The memory half of a card: stability (days) and difficulty.
///
/// Both values are `None` exactly when the card has never been reviewed, and
/// `Some` afterwards. Keeping them optional rather than defaulting to e.g. `0.0`
/// means the "never reviewed" case cannot silently turn into a formula input.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct MemoryState {
    /// FSRS stability in days; `None` for a never-reviewed card.
    pub stability: Option<f64>,
    /// FSRS difficulty in `1..=10`; `None` for a never-reviewed card.
    pub difficulty: Option<f64>,
}

/// A complete card as the scheduler sees it: no IDs, no timestamps.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct CardState {
    /// Current scheduling state.
    pub state: SchedState,
    /// Index into the learning/relearning step list; `None` when not stepping.
    pub step: Option<u32>,
    /// Stability and difficulty.
    pub memory: MemoryState,
}

impl CardState {
    /// A brand-new card: state `New`, no step, no memory.
    pub fn new() -> Self {
        Self::default()
    }
}

/// One review request: the card state plus the rating and elapsed days.
///
/// `fuzz_draw` makes interval fuzzing reproducible: `None` uses the crate RNG
/// (production), `Some(x)` uses `x` verbatim (the parity harness needs the same
/// draw on both sides).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ReviewInput {
    /// The card *before* the review.
    pub card: CardState,
    /// The rating the user gave.
    pub rating: Rating,
    /// Study days between the previous review and this one, as counted by the
    /// Python study calendar. Never re-derived from timestamps in Rust.
    pub elapsed_engine_days: u32,
    /// Optional injected fuzz draw in `[0, 1)`.
    pub fuzz_draw: Option<f64>,
}

impl ReviewInput {
    /// Build a review request with fuzzing left to the crate RNG.
    pub fn new(card: CardState, rating: Rating, elapsed_engine_days: u32) -> Self {
        Self {
            card,
            rating,
            elapsed_engine_days,
            fuzz_draw: None,
        }
    }
}

/// The card *after* a review, plus the raw interval.
///
/// `interval_micros` is the exact `timedelta` equivalent produced by
/// `py-fsrs` — minutes during learning, days after graduation — so the Python
/// side can add it to a `datetime` without losing precision.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ReviewResult {
    /// Scheduling state after the review.
    pub state: SchedState,
    /// Step index after the review, `None` when the card is not stepping.
    pub step: Option<u32>,
    /// Stability after the review, in days.
    pub stability: f64,
    /// Difficulty after the review, in `1..=10`.
    pub difficulty: f64,
    /// Raw interval in microseconds.
    pub interval_micros: i64,
}
