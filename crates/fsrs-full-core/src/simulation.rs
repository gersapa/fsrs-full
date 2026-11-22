//! Plain-Rust wrapper around the upstream aggregate simulator.
//!
//! `fsrs 6.6.2` owns the simulation math. This module exists for three reasons:
//!
//! * it keeps `SimulatorConfig`'s callback fields out of the public surface;
//! * it validates the inputs that upstream would otherwise turn into a panic
//!   (`WeightedIndex::new(...).unwrap()` on a bad probability row);
//! * it returns plain structs that the PyO3 layer can convert without exposing
//!   upstream types that are neither `Clone` nor `Serialize`.
//!
//! The schedule-accurate forecast lives in Python and calls `SchedulerEngine`;
//! this module is the *fast, statistical* path only. It has no timezone, DST or
//! real learning-step delays, and every caller must label its output as such.

use std::sync::Arc;

use crate::error::{FsrsError, FsrsResult};

pub const MAX_DECK_SIZE: usize = 200_000;
pub const MAX_LEARN_SPAN: usize = 36_500;
pub const MAX_STEPS: usize = 5;

#[derive(Debug, Clone, PartialEq)]
pub struct SimulationProfile {
    pub first_rating_prob: [f32; 4],
    pub review_rating_prob: [f32; 3],
    pub learning_step_transitions: [[f32; 4]; 3],
    pub relearning_step_transitions: [[f32; 4]; 3],
    pub state_rating_costs: [[f32; 4]; 3],
    pub learning_step_count: usize,
    pub relearning_step_count: usize,
}

impl Default for SimulationProfile {
    fn default() -> Self {
        let config = fsrs::SimulatorConfig::default();
        Self {
            first_rating_prob: config.first_rating_prob,
            review_rating_prob: config.review_rating_prob,
            learning_step_transitions: config.learning_step_transitions,
            relearning_step_transitions: config.relearning_step_transitions,
            state_rating_costs: config.state_rating_costs,
            learning_step_count: config.learning_step_count,
            relearning_step_count: config.relearning_step_count,
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct SimulationLimits {
    pub deck_size: usize,
    pub learn_span_days: usize,
    pub max_cost_per_day_seconds: f32,
    pub maximum_interval_days: f32,
    pub learn_limit_per_day: Option<usize>,
    pub review_limit_per_day: Option<usize>,
    pub new_cards_ignore_review_limit: bool,
    pub suspend_after_lapses: Option<u32>,
}

impl Default for SimulationLimits {
    fn default() -> Self {
        let config = fsrs::SimulatorConfig::default();
        Self {
            deck_size: config.deck_size,
            learn_span_days: config.learn_span,
            max_cost_per_day_seconds: config.max_cost_perday,
            maximum_interval_days: config.max_ivl,
            learn_limit_per_day: None,
            review_limit_per_day: None,
            new_cards_ignore_review_limit: config.new_cards_ignore_review_limit,
            suspend_after_lapses: None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SimulatedCard {
    pub stability: f32,
    pub difficulty: f32,
    pub last_date: f32,
    pub due: f32,
    pub interval: f32,
    pub lapses: u32,
    pub desired_retention: f32,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SimulationDay {
    pub day: usize,
    pub memorized: f32,
    pub reviews: usize,
    pub learn: usize,
    pub new_introduced: usize,
    pub introduced_total: usize,
    pub seconds: f32,
    pub correct: usize,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SimulationSeries {
    pub days: Vec<SimulationDay>,
    pub average_desired_retention: Option<f32>,
    pub cards: Vec<SimulatedCard>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RevlogInput {
    pub id_ms: i64,
    pub card_id: i64,
    pub button_chosen: u8,
    pub review_kind: u8,
    pub taken_millis: u32,
}

fn simulation_error(message: impl Into<String>) -> FsrsError {
    FsrsError::Simulation(message.into())
}

fn validate_parameters(parameters: &[f32]) -> FsrsResult<()> {
    if parameters.len() != 21 {
        return Err(simulation_error(format!(
            "expected 21 parameters, got {}",
            parameters.len()
        )));
    }
    if parameters.iter().any(|value| !value.is_finite()) {
        return Err(simulation_error("all parameters must be finite"));
    }
    // Let the optimizer crate apply its own bounds/expansion once, so a caller
    // that passes a legacy 17/19 vector still gets the upstream normalization.
    fsrs::check_and_fill_parameters(parameters)
        .map_err(|error| simulation_error(format!("invalid parameters: {error}")))?;
    Ok(())
}

fn validate_retention(desired_retention: f32) -> FsrsResult<()> {
    if !(desired_retention > 0.0 && desired_retention < 1.0) {
        return Err(simulation_error(
            "desired_retention must be strictly between 0 and 1",
        ));
    }
    Ok(())
}

fn validate_prob_row(row: &[f32], name: &str) -> FsrsResult<()> {
    let mut total = 0.0;
    for value in row {
        if !value.is_finite() || *value < 0.0 {
            return Err(simulation_error(format!(
                "{name} values must be finite and non-negative"
            )));
        }
        total += *value;
    }
    if total <= 0.0 {
        return Err(simulation_error(format!(
            "{name} must contain at least one positive value"
        )));
    }
    Ok(())
}

fn validate_profile(profile: &SimulationProfile) -> FsrsResult<()> {
    validate_prob_row(&profile.first_rating_prob, "first_rating_prob")?;
    validate_prob_row(&profile.review_rating_prob, "review_rating_prob")?;
    for (index, row) in profile.learning_step_transitions.iter().enumerate() {
        validate_prob_row(row, &format!("learning_step_transitions[{index}]"))?;
    }
    for (index, row) in profile.relearning_step_transitions.iter().enumerate() {
        validate_prob_row(row, &format!("relearning_step_transitions[{index}]"))?;
    }
    for (index, row) in profile.state_rating_costs.iter().enumerate() {
        if row.iter().any(|value| !value.is_finite() || *value < 0.0) {
            return Err(simulation_error(format!(
                "state_rating_costs[{index}] must be finite and non-negative"
            )));
        }
    }
    if profile.learning_step_count > MAX_STEPS {
        return Err(simulation_error(format!(
            "learning_step_count must be at most {MAX_STEPS}"
        )));
    }
    if profile.relearning_step_count > MAX_STEPS {
        return Err(simulation_error(format!(
            "relearning_step_count must be at most {MAX_STEPS}"
        )));
    }
    Ok(())
}

fn validate_limits(limits: &SimulationLimits) -> FsrsResult<()> {
    if !(1..=MAX_DECK_SIZE).contains(&limits.deck_size) {
        return Err(simulation_error(format!(
            "deck_size must be between 1 and {MAX_DECK_SIZE}"
        )));
    }
    if !(1..=MAX_LEARN_SPAN).contains(&limits.learn_span_days) {
        return Err(simulation_error(format!(
            "learn_span_days must be between 1 and {MAX_LEARN_SPAN}"
        )));
    }
    if !limits.max_cost_per_day_seconds.is_finite() || limits.max_cost_per_day_seconds <= 0.0 {
        return Err(simulation_error(
            "max_cost_per_day_seconds must be positive",
        ));
    }
    if !limits.maximum_interval_days.is_finite() || limits.maximum_interval_days < 1.0 {
        return Err(simulation_error(
            "maximum_interval_days must be at least one",
        ));
    }
    if let Some(lapses) = limits.suspend_after_lapses {
        if lapses == 0 {
            return Err(simulation_error(
                "suspend_after_lapses must be positive when set",
            ));
        }
    }
    Ok(())
}

fn validate_card(card: &SimulatedCard, allow_new: bool) -> FsrsResult<()> {
    if !card.stability.is_finite() || card.stability < 0.0 {
        return Err(simulation_error(
            "card stability must be finite and non-negative",
        ));
    }
    if !allow_new && card.stability <= 1e-9 {
        return Err(simulation_error(
            "simulate does not accept NEW cards (stability <= 1e-9); represent them through deck_size",
        ));
    }
    if !(1.0..=10.0).contains(&card.difficulty) {
        return Err(simulation_error("card difficulty must be between 1 and 10"));
    }
    for (name, value) in [
        ("last_date", card.last_date),
        ("due", card.due),
        ("interval", card.interval),
    ] {
        if !value.is_finite() {
            return Err(simulation_error(format!("card {name} must be finite")));
        }
    }
    if !(card.desired_retention > 0.0 && card.desired_retention < 1.0) {
        return Err(simulation_error(
            "card desired_retention must be between 0 and 1",
        ));
    }
    Ok(())
}

fn config_from(profile: &SimulationProfile, limits: &SimulationLimits) -> fsrs::SimulatorConfig {
    fsrs::SimulatorConfig {
        deck_size: limits.deck_size,
        learn_span: limits.learn_span_days,
        max_cost_perday: limits.max_cost_per_day_seconds,
        max_ivl: limits.maximum_interval_days,
        learn_limit: limits.learn_limit_per_day.unwrap_or(usize::MAX),
        review_limit: limits.review_limit_per_day.unwrap_or(usize::MAX),
        new_cards_ignore_review_limit: limits.new_cards_ignore_review_limit,
        suspend_after_lapses: limits.suspend_after_lapses,
        first_rating_prob: profile.first_rating_prob,
        review_rating_prob: profile.review_rating_prob,
        learning_step_transitions: profile.learning_step_transitions,
        relearning_step_transitions: profile.relearning_step_transitions,
        state_rating_costs: profile.state_rating_costs,
        learning_step_count: profile.learning_step_count,
        relearning_step_count: profile.relearning_step_count,
        post_scheduling_fn: None,
        review_priority_fn: None,
    }
}

fn to_fsrs_card(card: &SimulatedCard, parameters: &Arc<Vec<f32>>, id: i64) -> fsrs::Card {
    fsrs::Card {
        id,
        difficulty: card.difficulty,
        stability: card.stability,
        last_date: card.last_date,
        due: card.due,
        interval: card.interval,
        lapses: card.lapses,
        desired_retention: card.desired_retention,
        parameters: Arc::clone(parameters),
    }
}

fn from_fsrs_card(card: fsrs::Card) -> SimulatedCard {
    SimulatedCard {
        stability: card.stability,
        difficulty: card.difficulty,
        last_date: card.last_date,
        due: card.due,
        interval: card.interval,
        lapses: card.lapses,
        desired_retention: card.desired_retention,
    }
}

fn from_fsrs_result(result: fsrs::SimulationResult) -> SimulationSeries {
    let mut days = Vec::with_capacity(result.memorized_cnt_per_day.len());
    // Upstream seeds the cumulative counter with the number of existing cards
    // that have a real last_date, so day 0 is not zero. Subtract that baseline
    // to expose a per-day introduction count.
    let baseline = if result.introduced_cnt_per_day.is_empty() {
        0
    } else {
        result.introduced_cnt_per_day[0].saturating_sub(result.learn_cnt_per_day[0])
    };
    let mut previous_introduced = baseline;
    for index in 0..result.memorized_cnt_per_day.len() {
        let introduced_total = result.introduced_cnt_per_day[index];
        days.push(SimulationDay {
            day: index,
            memorized: result.memorized_cnt_per_day[index],
            reviews: result.review_cnt_per_day[index],
            learn: result.learn_cnt_per_day[index],
            new_introduced: introduced_total.saturating_sub(previous_introduced),
            introduced_total,
            seconds: result.cost_per_day[index],
            correct: result.correct_cnt_per_day[index],
        });
        previous_introduced = introduced_total;
    }
    SimulationSeries {
        days,
        average_desired_retention: result.average_desired_retention,
        cards: result.cards.into_iter().map(from_fsrs_card).collect(),
    }
}

fn map_error(error: fsrs::FSRSError) -> FsrsError {
    simulation_error(error.to_string())
}

/// Run the upstream aggregate simulator.
pub fn simulate(
    parameters: &[f32],
    desired_retention: f32,
    profile: &SimulationProfile,
    limits: &SimulationLimits,
    seed: Option<u64>,
    existing_cards: &[SimulatedCard],
) -> FsrsResult<SimulationSeries> {
    validate_parameters(parameters)?;
    validate_retention(desired_retention)?;
    validate_profile(profile)?;
    validate_limits(limits)?;
    if existing_cards.len() > limits.deck_size {
        return Err(simulation_error("existing_cards cannot exceed deck_size"));
    }
    for card in existing_cards {
        validate_card(card, false)?;
    }

    let config = config_from(profile, limits);
    let parameters = Arc::new(parameters.to_vec());
    let cards: Vec<fsrs::Card> = existing_cards
        .iter()
        .enumerate()
        .map(|(index, card)| to_fsrs_card(card, &parameters, index as i64 + 1))
        .collect();
    let result = fsrs::simulate(
        &config,
        parameters.as_slice(),
        desired_retention,
        seed,
        if cards.is_empty() { None } else { Some(cards) },
    )
    .map_err(map_error)?;
    Ok(from_fsrs_result(result))
}

/// Deterministic expected workload in seconds over the horizon.
///
/// This is a dynamic-programming estimate, not a simulation: it ignores
/// `learn_limit`/`review_limit` and uses a stability grid capped at 365 days.
pub fn expected_workload_seconds(
    parameters: &[f32],
    desired_retention: f32,
    profile: &SimulationProfile,
    limits: &SimulationLimits,
    existing_cards: &[SimulatedCard],
) -> FsrsResult<f32> {
    validate_parameters(parameters)?;
    validate_retention(desired_retention)?;
    validate_profile(profile)?;
    validate_limits(limits)?;
    if existing_cards.len() > limits.deck_size {
        return Err(simulation_error("existing_cards cannot exceed deck_size"));
    }
    for card in existing_cards {
        validate_card(card, true)?;
    }
    let config = config_from(profile, limits);
    let parameters = Arc::new(parameters.to_vec());
    let result = if existing_cards.is_empty() {
        fsrs::expected_workload(parameters.as_slice(), desired_retention, &config)
    } else {
        let cards: Vec<fsrs::Card> = existing_cards
            .iter()
            .enumerate()
            .map(|(index, card)| to_fsrs_card(card, &parameters, index as i64 + 1))
            .collect();
        fsrs::expected_workload_with_existing_cards(
            parameters.as_slice(),
            desired_retention,
            &config,
            &cards,
        )
    }
    .map_err(map_error)?;
    Ok(result)
}

/// Brent search for the retention that minimises cost per memorised card.
///
/// Slow: the search averages 16–180 simulations per evaluation. Callers must
/// keep it off interactive paths; there is no cancellation in this version.
pub fn optimal_retention(
    parameters: &[f32],
    profile: &SimulationProfile,
    limits: &SimulationLimits,
    existing_cards: &[SimulatedCard],
) -> FsrsResult<f32> {
    validate_parameters(parameters)?;
    validate_profile(profile)?;
    validate_limits(limits)?;
    if existing_cards.len() > limits.deck_size {
        return Err(simulation_error("existing_cards cannot exceed deck_size"));
    }
    for card in existing_cards {
        validate_card(card, true)?;
    }
    let config = config_from(profile, limits);
    let parameters = Arc::new(parameters.to_vec());
    let cards: Vec<fsrs::Card> = existing_cards
        .iter()
        .enumerate()
        .map(|(index, card)| to_fsrs_card(card, &parameters, index as i64 + 1))
        .collect();
    let result = fsrs::optimal_retention(
        &config,
        parameters.as_slice(),
        |_| true,
        if cards.is_empty() { None } else { Some(cards) },
        None,
    )
    .map_err(map_error)?;
    Ok(result)
}

/// Calibrate a learner profile from Anki-shaped review logs.
pub fn extract_profile(
    revlogs: &[RevlogInput],
    day_cutoff_seconds: i64,
    smooth: bool,
) -> SimulationProfile {
    let entries: Vec<fsrs::RevlogEntry> = revlogs
        .iter()
        .map(|entry| fsrs::RevlogEntry {
            id: entry.id_ms,
            cid: entry.card_id,
            usn: 0,
            button_chosen: entry.button_chosen,
            interval: 0,
            last_interval: 0,
            ease_factor: 2500,
            taken_millis: entry.taken_millis,
            review_kind: review_kind(entry.review_kind),
        })
        .collect();
    let config = fsrs::extract_simulator_config(entries, day_cutoff_seconds, smooth);
    SimulationProfile {
        first_rating_prob: config.first_rating_prob,
        review_rating_prob: config.review_rating_prob,
        learning_step_transitions: config.learning_step_transitions,
        relearning_step_transitions: config.relearning_step_transitions,
        state_rating_costs: config.state_rating_costs,
        learning_step_count: config.learning_step_count,
        relearning_step_count: config.relearning_step_count,
    }
}

fn review_kind(value: u8) -> fsrs::RevlogReviewKind {
    match value {
        1 => fsrs::RevlogReviewKind::Review,
        2 => fsrs::RevlogReviewKind::Relearning,
        3 => fsrs::RevlogReviewKind::Filtered,
        4 => fsrs::RevlogReviewKind::Manual,
        _ => fsrs::RevlogReviewKind::Learning,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn weights() -> Vec<f32> {
        fsrs::check_and_fill_parameters(&[]).expect("defaults")
    }

    fn small_limits() -> SimulationLimits {
        SimulationLimits {
            deck_size: 20,
            learn_span_days: 10,
            learn_limit_per_day: Some(5),
            review_limit_per_day: Some(50),
            ..SimulationLimits::default()
        }
    }

    #[test]
    fn same_seed_produces_identical_series() {
        let profile = SimulationProfile::default();
        let limits = small_limits();
        let first = simulate(&weights(), 0.9, &profile, &limits, Some(42), &[]).expect("first");
        let second = simulate(&weights(), 0.9, &profile, &limits, Some(42), &[]).expect("second");
        assert_eq!(first, second);
        assert_eq!(first.days.len(), 10);
    }

    #[test]
    fn bad_probabilities_are_errors_not_panics() {
        let profile = SimulationProfile {
            first_rating_prob: [0.0, 0.0, 0.0, 0.0],
            ..SimulationProfile::default()
        };
        let error = simulate(&weights(), 0.9, &profile, &small_limits(), Some(1), &[])
            .expect_err("must reject");
        assert!(matches!(error, FsrsError::Simulation(_)));
    }

    #[test]
    fn new_cards_are_rejected_for_simulate() {
        let card = SimulatedCard {
            stability: 0.0,
            difficulty: 5.0,
            last_date: -1.0,
            due: 0.0,
            interval: 0.0,
            lapses: 0,
            desired_retention: 0.9,
        };
        let error = simulate(
            &weights(),
            0.9,
            &SimulationProfile::default(),
            &small_limits(),
            Some(1),
            &[card],
        )
        .expect_err("must reject");
        assert!(matches!(error, FsrsError::Simulation(_)));
    }

    #[test]
    fn zero_horizon_and_empty_deck_are_rejected() {
        let mut limits = small_limits();
        limits.learn_span_days = 0;
        assert!(simulate(
            &weights(),
            0.9,
            &SimulationProfile::default(),
            &limits,
            Some(1),
            &[]
        )
        .is_err());
        let mut limits = small_limits();
        limits.deck_size = 0;
        assert!(simulate(
            &weights(),
            0.9,
            &SimulationProfile::default(),
            &limits,
            Some(1),
            &[]
        )
        .is_err());
    }

    #[test]
    fn workload_is_finite_and_positive() {
        let value = expected_workload_seconds(
            &weights(),
            0.9,
            &SimulationProfile::default(),
            &small_limits(),
            &[],
        )
        .expect("workload");
        assert!(value.is_finite() && value > 0.0);
    }

    #[test]
    fn extracting_from_empty_logs_returns_defaults() {
        let profile = extract_profile(&[], 0, true);
        let default = SimulationProfile::default();
        assert_eq!(profile.learning_step_count, default.learning_step_count);
        assert!(profile
            .first_rating_prob
            .iter()
            .all(|value| value.is_finite()));
    }
}
