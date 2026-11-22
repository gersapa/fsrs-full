//! The FSRS-6 card state machine — a line-by-line port of `py-fsrs 6.3.2`
//! `Scheduler.review_card`.
//!
//! The engine is a pure function of `(card state, rating, elapsed days, config)`.
//! It never reads a clock, never sees a timezone and never looks at a review
//! history: the Python layer owns the study calendar and passes the elapsed
//! count in (`elapsed_engine_days`). That is the whole point of the
//! `SchedulerEngine` port.
//!
//! ## How `py-fsrs`' elapsed-days test maps onto this module
//!
//! The reference computes `days_since_last_review = (now - card.last_review).days`
//! and tests `days_since_last_review < 1` for the same-day branch. That quantity
//! is exactly `elapsed_engine_days`, which the caller supplies, so the test
//! becomes `elapsed_engine_days == 0` — no timestamp ever enters Rust.
//!
//! A `Learning` card with no stability/difficulty is the domain's `NEW` state
//! (trap T9). The reference checks for "no memory" *before* the same-day test, so
//! a never-reviewed card takes the initial formulas no matter what elapsed value
//! arrives.
//!
//! ## Interval units
//!
//! The reference builds a `timedelta`: minutes while a card is stepping, whole
//! days once it has graduated. Both are returned here as integer microseconds so
//! that `datetime` arithmetic stays entirely in Python.

use crate::error::{FsrsError, FsrsResult};
use crate::fuzz::{apply_fuzz, DAY_US};
use crate::memory::{
    initial_difficulty, initial_stability, next_difficulty, next_interval, next_stability,
    retrievability, short_term_stability,
};
use crate::params::SchedulerParams;
use crate::types::{CardState, MemoryState, Rating, ReviewInput, ReviewResult, SchedState};

/// `timedelta(days=days)` expressed in microseconds.
fn days_to_micros(days: u32) -> i64 {
    i64::from(days) * DAY_US
}

/// `timedelta * float` for an integer-microsecond step.
///
/// Trap T2: CPython implements `timedelta.__mul__(float)` as
/// `round(usec * other)` with `round()` being half-to-even. `(60s * 1.5)` is
/// exact either way, but a 3-minute step would not be, so the rounding mode is
/// reproduced rather than assumed.
fn scale_step_micros(micros: i64, factor: f64) -> i64 {
    (micros as f64 * factor).round_ties_even() as i64
}

/// `timedelta / float` for an integer-microsecond step.
///
/// Trap T2 again: `timedelta.__truediv__(float)` is `round(usec / other)`,
/// half-to-even.
fn divide_step_micros(micros: i64, divisor: f64) -> i64 {
    (micros as f64 / divisor).round_ties_even() as i64
}

/// What the shared learning/relearning step logic decided for one review.
enum StepOutcome {
    /// The card stays in its current state and steps to `step`.
    Stay {
        /// Step index after the review.
        step: u32,
        /// Interval in microseconds, taken from the step list.
        interval_micros: i64,
    },
    /// The card leaves the step machinery and enters `Review`.
    Graduate,
}

/// The reference's step logic, shared verbatim by `Learning` and `Relearning`.
///
/// ```text
/// if len(steps) == 0 or (step >= len(steps) and rating != Again):
///     graduate to Review
/// else:
///     Again: step = 0;            interval = steps[0]
///     Hard:  step unchanged;      interval = steps[0] * 1.5        (one step)
///                                        or (steps[0]+steps[1])/2 (two or more)
///                                        or steps[step]
///     Good:  step += 1, or graduate when this was the last step
///     Easy:  graduate
/// ```
///
/// The `len(steps) == 0 or step >= len(steps)` guard is the reference's defence
/// against a card scheduled by a scheduler with *more* steps than the current
/// one. `Again` is deliberately excluded: a lapse always restarts at step 0, so
/// the guard cannot fire for it.
fn advance_steps(steps: &[i64], step: u32, rating: Rating) -> FsrsResult<StepOutcome> {
    let index = step as usize;

    if steps.is_empty() || (index >= steps.len() && rating != Rating::Again) {
        return Ok(StepOutcome::Graduate);
    }

    match rating {
        Rating::Again => Ok(StepOutcome::Stay {
            step: 0,
            interval_micros: *steps.first().ok_or(FsrsError::InvalidState)?,
        }),
        Rating::Hard => {
            let interval_micros = if index == 0 && steps.len() == 1 {
                scale_step_micros(steps[0], 1.5)
            } else if index == 0 && steps.len() >= 2 {
                divide_step_micros(steps[0] + steps[1], 2.0)
            } else {
                *steps.get(index).ok_or(FsrsError::InvalidState)?
            };
            // "card step stays the same"
            Ok(StepOutcome::Stay {
                step,
                interval_micros,
            })
        }
        Rating::Good => {
            let next = index + 1;
            if next == steps.len() {
                // the last step
                Ok(StepOutcome::Graduate)
            } else {
                Ok(StepOutcome::Stay {
                    step: next as u32,
                    interval_micros: *steps.get(next).ok_or(FsrsError::InvalidState)?,
                })
            }
        }
        Rating::Easy => Ok(StepOutcome::Graduate),
    }
}

/// Update stability and difficulty for a card that already has a memory state.
///
/// Both new values are computed from the *old* difficulty, exactly as the
/// reference does (`_next_difficulty` never sees the freshly written stability).
fn advance_memory_known(
    card: &mut CardState,
    rating: Rating,
    elapsed_engine_days: u32,
    params: &SchedulerParams,
) -> FsrsResult<()> {
    let stability = card.memory.stability.ok_or(FsrsError::InvalidState)?;
    let difficulty = card.memory.difficulty.ok_or(FsrsError::InvalidState)?;

    let (next_stability_value, next_difficulty_value) = if elapsed_engine_days < 1 {
        (
            short_term_stability(params, stability, rating),
            next_difficulty(params, difficulty, rating),
        )
    } else {
        let r = retrievability(params, Some(stability), elapsed_engine_days);
        (
            next_stability(params, difficulty, stability, r, rating),
            next_difficulty(params, difficulty, rating),
        )
    };

    card.memory = MemoryState {
        stability: Some(next_stability_value),
        difficulty: Some(next_difficulty_value),
    };
    Ok(())
}

/// Update stability and difficulty for a card in `Learning`, which may be brand
/// new.
///
/// The reference's order matters: "no memory" is tested *first*, so a new card
/// takes the initial formulas even when an elapsed count is present.
fn advance_memory_learning(
    card: &mut CardState,
    rating: Rating,
    elapsed_engine_days: u32,
    params: &SchedulerParams,
) -> FsrsResult<()> {
    if card.memory.stability.is_some() && card.memory.difficulty.is_some() {
        return advance_memory_known(card, rating, elapsed_engine_days, params);
    }

    card.memory = MemoryState {
        stability: Some(initial_stability(params, rating)),
        difficulty: Some(initial_difficulty(params, rating, true)),
    };
    Ok(())
}

/// Enter `Review` with a whole-day interval derived from the new stability.
fn graduate(mut card: CardState, params: &SchedulerParams) -> FsrsResult<(CardState, i64)> {
    card.state = SchedState::Review;
    card.step = None;
    let stability = card.memory.stability.ok_or(FsrsError::InvalidState)?;
    Ok((card, days_to_micros(next_interval(params, stability))))
}

/// `State.Learning` / a never-reviewed card.
fn learning(
    mut card: CardState,
    rating: Rating,
    elapsed_engine_days: u32,
    params: &SchedulerParams,
) -> FsrsResult<(CardState, i64)> {
    advance_memory_learning(&mut card, rating, elapsed_engine_days, params)?;

    let step = card.step.ok_or(FsrsError::InvalidState)?;
    match advance_steps(&params.learning_steps_us, step, rating)? {
        StepOutcome::Graduate => graduate(card, params),
        StepOutcome::Stay {
            step,
            interval_micros,
        } => {
            card.step = Some(step);
            Ok((card, interval_micros))
        }
    }
}

/// `State.Review`: a graduated card.
fn review_state(
    mut card: CardState,
    rating: Rating,
    elapsed_engine_days: u32,
    params: &SchedulerParams,
) -> FsrsResult<(CardState, i64)> {
    advance_memory_known(&mut card, rating, elapsed_engine_days, params)?;
    let stability = card.memory.stability.ok_or(FsrsError::InvalidState)?;

    match rating {
        Rating::Again => {
            // "if there are no relearning steps (they were left blank)"
            if params.relearning_steps_us.is_empty() {
                Ok((card, days_to_micros(next_interval(params, stability))))
            } else {
                card.state = SchedState::Relearning;
                card.step = Some(0);
                Ok((
                    card,
                    *params
                        .relearning_steps_us
                        .first()
                        .ok_or(FsrsError::InvalidState)?,
                ))
            }
        }
        // Hard | Good | Easy
        _ => Ok((card, days_to_micros(next_interval(params, stability)))),
    }
}

/// `State.Relearning`: a lapsed card working through the relearning steps.
fn relearning(
    mut card: CardState,
    rating: Rating,
    elapsed_engine_days: u32,
    params: &SchedulerParams,
) -> FsrsResult<(CardState, i64)> {
    advance_memory_known(&mut card, rating, elapsed_engine_days, params)?;

    let step = card.step.ok_or(FsrsError::InvalidState)?;
    match advance_steps(&params.relearning_steps_us, step, rating)? {
        StepOutcome::Graduate => graduate(card, params),
        StepOutcome::Stay {
            step,
            interval_micros,
        } => {
            card.step = Some(step);
            Ok((card, interval_micros))
        }
    }
}

/// Advance a card by exactly one review.
///
/// Returns the next state, the next step index, the new stability/difficulty and
/// the raw interval in microseconds (minutes while stepping, days once
/// graduated), so the caller can build a `datetime` due date without any
/// day-vs-minute special cases.
///
/// Dispatches to one function per source state (`learning`, `review_state`,
/// `relearning`) so each branch stays auditable against the reference.
///
/// Fuzzing is applied only when the configuration enables it **and** the card
/// ends up in `Review`, matching the reference's post-processing step; a
/// step-sized interval is never fuzzed.
pub fn review(input: &ReviewInput, params: &SchedulerParams) -> FsrsResult<ReviewResult> {
    review_with_fuzzing(input, params, params.enable_fuzzing)
}

/// [`review`] with a per-call fuzzing override.
///
/// A prevalidated native scheduler handle keeps one [`SchedulerParams`] and uses
/// this entry point so callers can override the preset's fuzzing flag without
/// rebuilding the parameter set.
pub fn review_with_fuzzing(
    input: &ReviewInput,
    params: &SchedulerParams,
    enable_fuzzing: bool,
) -> FsrsResult<ReviewResult> {
    let mut card = input.card;

    // Trap T9: the domain's NEW is py-fsrs' Learning with step 0 and no memory.
    if card.state == SchedState::New {
        card.state = SchedState::Learning;
        card.step = Some(card.step.unwrap_or(0));
    }

    let (next, interval_micros) = match card.state {
        SchedState::Learning => learning(card, input.rating, input.elapsed_engine_days, params)?,
        SchedState::Review => review_state(card, input.rating, input.elapsed_engine_days, params)?,
        SchedState::Relearning => {
            relearning(card, input.rating, input.elapsed_engine_days, params)?
        }
        SchedState::New => return Err(FsrsError::InvalidState),
    };

    let interval_micros = if enable_fuzzing && next.state == SchedState::Review {
        // Every Review-state interval is a whole number of days, so this division
        // is exact and no rounding decision is made here.
        debug_assert_eq!(
            interval_micros % DAY_US,
            0,
            "review intervals must be whole days before fuzzing"
        );
        let days = interval_micros / DAY_US;
        apply_fuzz(days, params.maximum_interval, input.fuzz_draw) * DAY_US
    } else {
        interval_micros
    };

    Ok(ReviewResult {
        state: next.state,
        step: next.step,
        stability: next.memory.stability.ok_or(FsrsError::InvalidState)?,
        difficulty: next.memory.difficulty.ok_or(FsrsError::InvalidState)?,
        interval_micros,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_support::{card, default_params, params_with_steps};

    const MINUTE: i64 = 60 * 1_000_000;

    fn review_state_card(stability: f64, difficulty: f64) -> CardState {
        card(SchedState::Review, None, Some(stability), Some(difficulty))
    }

    fn run(input: &ReviewInput, params: &SchedulerParams) -> ReviewResult {
        review(input, params).expect("review should succeed")
    }

    #[test]
    fn new_card_good_advances_to_the_second_step() {
        let params = default_params();
        let result = run(
            &ReviewInput::new(CardState::new(), Rating::Good, 0),
            &params,
        );
        assert_eq!(result.state, SchedState::Learning);
        assert_eq!(result.step, Some(1));
        assert_eq!(result.interval_micros, 10 * MINUTE);
        assert_eq!(result.stability, 2.3065);
        assert!(
            (result.difficulty - 6.4133 + std::f64::consts::E.powf(0.8334 * 2.0) - 1.0).abs()
                < 1e-12
        );
    }

    #[test]
    fn new_card_again_restarts_the_first_step() {
        let params = default_params();
        let result = run(
            &ReviewInput::new(CardState::new(), Rating::Again, 0),
            &params,
        );
        assert_eq!(result.state, SchedState::Learning);
        assert_eq!(result.step, Some(0));
        assert_eq!(result.interval_micros, MINUTE);
        assert_eq!(result.stability, 0.212);
    }

    #[test]
    fn new_card_hard_uses_one_and_a_half_steps() {
        let params = default_params();
        let result = run(
            &ReviewInput::new(CardState::new(), Rating::Hard, 0),
            &params,
        );
        assert_eq!(result.state, SchedState::Learning);
        assert_eq!(result.step, Some(0));
        // two steps -> (1min + 10min) / 2
        assert_eq!(result.interval_micros, 330 * 1_000_000);

        let single = params_with_steps(&[MINUTE], &[]);
        let hard = run(
            &ReviewInput::new(CardState::new(), Rating::Hard, 0),
            &single,
        );
        assert_eq!(hard.interval_micros, 90 * 1_000_000);
    }

    #[test]
    fn new_card_easy_graduates() {
        let params = default_params();
        let result = run(
            &ReviewInput::new(CardState::new(), Rating::Easy, 0),
            &params,
        );
        assert_eq!(result.state, SchedState::Review);
        assert_eq!(result.step, None);
        assert_eq!(
            result.interval_micros,
            days_to_micros(next_interval(&params, 8.2956))
        );
    }

    #[test]
    fn every_state_accepts_every_rating() {
        let params = default_params();
        let states = [
            (SchedState::New, None, None, None),
            (SchedState::Learning, Some(0), Some(2.5), Some(5.0)),
            (SchedState::Review, None, Some(10.0), Some(5.0)),
            (SchedState::Relearning, Some(0), Some(10.0), Some(5.0)),
        ];
        for (state, step, stability, difficulty) in states {
            for rating in Rating::ALL {
                let input = ReviewInput::new(card(state, step, stability, difficulty), rating, 3);
                let result = run(&input, &params);
                assert!(result.stability >= 0.001, "{state:?}/{rating:?}");
                assert!(result.interval_micros > 0, "{state:?}/{rating:?}");
                assert!(
                    result.state == SchedState::Review || result.step.is_some(),
                    "{state:?}/{rating:?} left a stepping card without a step"
                );
                assert!(
                    result.state != SchedState::Review || result.step.is_none(),
                    "{state:?}/{rating:?} left a reviewer card with a step"
                );
            }
        }
    }

    #[test]
    fn empty_learning_steps_graduate_on_every_rating() {
        let params = params_with_steps(&[], &[]);
        for rating in Rating::ALL {
            let result = run(&ReviewInput::new(CardState::new(), rating, 0), &params);
            assert_eq!(result.state, SchedState::Review, "{rating:?}");
            assert_eq!(result.step, None, "{rating:?}");
        }
    }

    #[test]
    fn step_beyond_the_configured_count_is_the_more_steps_edge_case() {
        let params = params_with_steps(&[MINUTE], &[]);
        // The card was scheduled by a scheduler with two steps; this one has one.
        for rating in [Rating::Hard, Rating::Good, Rating::Easy] {
            let input = ReviewInput::new(
                card(SchedState::Learning, Some(5), Some(4.0), Some(5.0)),
                rating,
                2,
            );
            let result = run(&input, &params);
            assert_eq!(result.state, SchedState::Review, "{rating:?}");
            assert_eq!(result.step, None, "{rating:?}");
        }
        // Again is exempt: it restarts at step 0.
        let again = ReviewInput::new(
            card(SchedState::Learning, Some(5), Some(4.0), Some(5.0)),
            Rating::Again,
            2,
        );
        let result = run(&again, &params);
        assert_eq!(result.state, SchedState::Learning);
        assert_eq!(result.step, Some(0));
        assert_eq!(result.interval_micros, MINUTE);
    }

    #[test]
    fn review_without_relearning_steps_stays_in_review_on_a_lapse() {
        let params = params_with_steps(&[MINUTE], &[]);
        let input = ReviewInput::new(review_state_card(10.0, 5.0), Rating::Again, 3);
        let result = run(&input, &params);
        assert_eq!(result.state, SchedState::Review);
        assert_eq!(result.step, None);
        assert_eq!(result.interval_micros % DAY_US, 0);
    }

    #[test]
    fn review_with_relearning_steps_enters_relearning_on_a_lapse() {
        let params = default_params();
        let input = ReviewInput::new(review_state_card(10.0, 5.0), Rating::Again, 3);
        let result = run(&input, &params);
        assert_eq!(result.state, SchedState::Relearning);
        assert_eq!(result.step, Some(0));
        assert_eq!(result.interval_micros, 10 * MINUTE);
    }

    #[test]
    fn same_day_and_next_day_take_different_stability_paths() {
        let params = default_params();
        let same_day = run(
            &ReviewInput::new(review_state_card(10.0, 5.0), Rating::Good, 0),
            &params,
        );
        let next_day = run(
            &ReviewInput::new(review_state_card(10.0, 5.0), Rating::Good, 1),
            &params,
        );
        assert_eq!(
            same_day.stability,
            short_term_stability(&params, 10.0, Rating::Good)
        );
        let r = retrievability(&params, Some(10.0), 1);
        assert_eq!(
            next_day.stability,
            next_stability(&params, 5.0, 10.0, r, Rating::Good)
        );
        assert_ne!(same_day.stability.to_bits(), next_day.stability.to_bits());
    }

    #[test]
    fn maximum_interval_caps_a_graduation() {
        let mut params = default_params();
        params.maximum_interval = 5;

        let input = ReviewInput::new(
            card(SchedState::Learning, Some(0), Some(10_000.0), Some(5.0)),
            Rating::Easy,
            10,
        );
        let result = run(&input, &params);
        assert_eq!(result.state, SchedState::Review);
        assert_eq!(result.interval_micros, 5 * DAY_US);

        let unlimited = run(&input, &default_params());
        assert!(unlimited.interval_micros > result.interval_micros);
    }

    #[test]
    fn fuzzing_applies_only_to_review_state() {
        let mut params = default_params();
        params.enable_fuzzing = true;

        // A step-sized interval is never fuzzed.
        let learning = run(
            &ReviewInput {
                card: CardState::new(),
                rating: Rating::Good,
                elapsed_engine_days: 0,
                fuzz_draw: Some(0.0),
            },
            &params,
        );
        assert_eq!(learning.interval_micros, 10 * MINUTE);

        // A review interval is: draw 0.0 selects the low bound.
        let input = ReviewInput {
            card: review_state_card(10.0, 5.0),
            rating: Rating::Good,
            elapsed_engine_days: 3,
            fuzz_draw: Some(0.0),
        };
        let unfuzzed = run(
            &ReviewInput {
                fuzz_draw: None,
                ..input
            },
            &params_with_steps(&[MINUTE], &[]), // enable_fuzzing stays false
        );
        let fuzzed = run(&input, &params);
        let plain_days = unfuzzed.interval_micros / DAY_US;
        let (low, high) = crate::fuzz::fuzz_range(plain_days, params.maximum_interval);
        assert_eq!(fuzzed.interval_micros, low * DAY_US);
        assert!(fuzzed.interval_micros <= high * DAY_US);
    }

    #[test]
    fn new_card_ignores_elapsed_days() {
        let params = default_params();
        for elapsed in [0, 1, 30, 4000] {
            let result = run(
                &ReviewInput::new(CardState::new(), Rating::Good, elapsed),
                &params,
            );
            assert_eq!(result.stability, 2.3065, "elapsed {elapsed}");
            assert_eq!(result.step, Some(1), "elapsed {elapsed}");
        }
    }

    #[test]
    fn unknown_state_is_rejected() {
        let mut input = ReviewInput::new(CardState::new(), Rating::Good, 0);
        input.card.state = SchedState::New;
        input.card.memory = MemoryState::default();
        assert!(review(&input, &default_params()).is_ok());

        // A `Review` card without memory is not a legal card.
        let bad = ReviewInput::new(card(SchedState::Review, None, None, None), Rating::Good, 1);
        assert_eq!(
            review(&bad, &default_params()),
            Err(FsrsError::InvalidState)
        );
    }

    #[test]
    fn training_a_card_from_new_to_review_then_lapsing_works() {
        let params = default_params();
        let mut card = CardState::new();
        let mut reviews = 0;

        // Good, Good graduates a two-step card.
        for _ in 0..2 {
            let result = run(&ReviewInput::new(card, Rating::Good, 0), &params);
            card = CardState {
                state: result.state,
                step: result.step,
                memory: MemoryState {
                    stability: Some(result.stability),
                    difficulty: Some(result.difficulty),
                },
            };
            reviews += 1;
            if card.state == SchedState::Review {
                break;
            }
        }
        assert_eq!(card.state, SchedState::Review);
        assert_eq!(reviews, 2);

        // A lapse with relearning steps lands in Relearning at step 0.
        let lapsed = run(&ReviewInput::new(card, Rating::Again, 5), &params);
        assert_eq!(lapsed.state, SchedState::Relearning);
        assert_eq!(lapsed.step, Some(0));
    }
}
