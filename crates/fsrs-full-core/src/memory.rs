//! The FSRS-6 memory formulas, ported from `py-fsrs 6.3.2` `Scheduler`.
//!
//! All arithmetic is `f64`; the optimizer is the only place that uses `f32`.
//! Three traps matter and are documented on the functions that hit them:
//!
//! * `math.e ** x` is **not** interchangeable with `x.exp()`; the port uses
//!   `std::f64::consts::E.powf(x)` at the same sites. The `ulp_probe` binary
//!   proves that `E.powf` reproduces `math.e ** x` bit for bit on this platform.
//! * Every `round()` in the reference is Python's round-half-to-even.
//! * Clamping (`clamp_stability`, `clamp_difficulty`) is not optional.
//!
//! Every expression below keeps the reference's *evaluation order*, not just its
//! algebra: floating-point addition and multiplication are not associative, so
//! `a * b * c` must not become `a * (b * c)`.

use crate::params::{
    factor_for_decay, SchedulerParams, MAX_DIFFICULTY, MIN_DIFFICULTY, STABILITY_MIN,
};
use crate::types::Rating;

/// Euler's number, spelled out because `py-fsrs` writes `math.e ** x`.
const E: f64 = std::f64::consts::E;

/// Seconds in one day, for converting raw elapsed seconds to fractional days.
const SECONDS_PER_DAY: f64 = 86_400.0;

/// Clamp a stability to [`STABILITY_MIN`] (`max(s, 0.001)`).
pub fn clamp_stability(stability: f64) -> f64 {
    stability.max(STABILITY_MIN)
}

/// Clamp a difficulty into `[MIN_DIFFICULTY, MAX_DIFFICULTY]`.
///
/// Equivalent to the reference's `min(max(d, 1.0), 10.0)` for every finite
/// value; the bounds are compile-time constants so `clamp` cannot panic here.
pub fn clamp_difficulty(difficulty: f64) -> f64 {
    difficulty.clamp(MIN_DIFFICULTY, MAX_DIFFICULTY)
}

/// Stability of a card's very first review: `clamp_stability(w[grade - 1])`.
pub fn initial_stability(params: &SchedulerParams, rating: Rating) -> f64 {
    clamp_stability(params.weights[usize::from(rating.as_u8()) - 1])
}

/// Difficulty of a card's very first review.
///
/// Reference: `w[4] - (math.e ** (w[5] * (grade - 1))) + 1`, i.e. the subtraction
/// happens before the `+ 1`.
///
/// `clamp = false` is used by [`next_difficulty`] to recompute the same quantity
/// unclamped, exactly as the reference does.
pub fn initial_difficulty(params: &SchedulerParams, rating: Rating, clamp: bool) -> f64 {
    if rating == Rating::Easy {
        return if clamp {
            clamp_difficulty(params.initial_easy_difficulty)
        } else {
            params.initial_easy_difficulty
        };
    }
    let exponent = params.weights[5] * (f64::from(rating.as_u8()) - 1.0);
    let value = params.weights[4] - E.powf(exponent) + 1.0;
    if clamp {
        clamp_difficulty(value)
    } else {
        value
    }
}

/// Difficulty after a review of an already-known card.
///
/// Reference `_next_difficulty`:
///
/// ```text
/// arg1  = initial_difficulty(Easy, clamp=False)
/// delta = -(w[6] * (grade - 3))
/// arg2  = difficulty + (10 - difficulty) * delta / 9
/// w[7] * arg1 + (1 - w[7]) * arg2      # mean reversion, then clamp
/// ```
pub fn next_difficulty(params: &SchedulerParams, difficulty: f64, rating: Rating) -> f64 {
    let weights = &params.weights;

    let arg1 = params.initial_easy_difficulty;

    let delta = -(weights[6] * (f64::from(rating.as_u8()) - 3.0));
    let linear_damping = (10.0 - difficulty) * delta / 9.0;
    let arg2 = difficulty + linear_damping;

    let mean_reversion = weights[7] * arg1 + (1.0 - weights[7]) * arg2;

    clamp_difficulty(mean_reversion)
}

/// Stability change for a same-day review (learning/relearning steps).
///
/// Reference `_short_term_stability`:
///
/// ```text
/// inc = (math.e ** (w[17] * (grade - 3 + w[18]))) * (s ** -w[19])
/// if grade in (Hard, Good, Easy): inc = max(inc, 1.0)
/// clamp_stability(s * inc)
/// ```
pub fn short_term_stability(params: &SchedulerParams, stability: f64, rating: Rating) -> f64 {
    let weights = &params.weights;

    let exponent = weights[17] * (f64::from(rating.as_u8()) - 3.0 + weights[18]);
    let mut increase = E.powf(exponent) * stability.powf(-weights[19]);

    if rating != Rating::Again {
        increase = increase.max(1.0);
    }

    clamp_stability(stability * increase)
}

/// Stability after a lapse (rating `Again` on a review-state card).
///
/// Reference `_next_forget_stability`:
///
/// ```text
/// long  = w[11] * d ** -w[12] * ((s + 1) ** w[13] - 1) * (math.e ** ((1 - r) * w[14]))
/// short = s / (math.e ** (w[17] * w[18]))
/// min(long, short)
/// ```
pub fn forget_stability(
    params: &SchedulerParams,
    difficulty: f64,
    stability: f64,
    retrievability: f64,
) -> f64 {
    let weights = &params.weights;

    let long_term = weights[11]
        * difficulty.powf(-weights[12])
        * ((stability + 1.0).powf(weights[13]) - 1.0)
        * E.powf((1.0 - retrievability) * weights[14]);

    let short_term = stability / E.powf(weights[17] * weights[18]);

    long_term.min(short_term)
}

/// Stability after a successful review of a review-state card.
///
/// Reference `_next_recall_stability`:
///
/// ```text
/// hard = w[15] if grade == Hard else 1
/// easy = w[16] if grade == Easy else 1
/// s * (1 + (math.e ** w[8]) * (11 - d) * (s ** -w[9])
///        * (math.e ** ((1 - r) * w[10]) - 1) * hard * easy)
/// ```
pub fn recall_stability(
    params: &SchedulerParams,
    difficulty: f64,
    stability: f64,
    retrievability: f64,
    rating: Rating,
) -> f64 {
    let weights = &params.weights;

    // The reference multiplies by the *integer* `1` when the bonus does not
    // apply; that is exact, so `1.0` is the same thing here.
    let hard_penalty = if rating == Rating::Hard {
        weights[15]
    } else {
        1.0
    };
    let easy_bonus = if rating == Rating::Easy {
        weights[16]
    } else {
        1.0
    };

    stability
        * (1.0
            + E.powf(weights[8])
                * (11.0 - difficulty)
                * stability.powf(-weights[9])
                * (E.powf((1.0 - retrievability) * weights[10]) - 1.0)
                * hard_penalty
                * easy_bonus)
}

/// Stability after any review of a known card: forget for `Again`, recall
/// otherwise, then clamp.
///
/// Reference `_next_stability`. The clamp lives here, not in the two helpers, so
/// this must stay the only public entry point for the "long-term" update. The
/// reference's `raise ValueError(f"Unknown rating: {rating}")` cannot happen here
/// because [`Rating`] is exhaustive.
pub fn next_stability(
    params: &SchedulerParams,
    difficulty: f64,
    stability: f64,
    retrievability: f64,
    rating: Rating,
) -> f64 {
    let value = if rating == Rating::Again {
        forget_stability(params, difficulty, stability, retrievability)
    } else {
        recall_stability(params, difficulty, stability, retrievability, rating)
    };
    clamp_stability(value)
}

/// Retrievability after `elapsed_engine_days` days at `stability`.
///
/// Reference: `(1 + FACTOR * elapsed / stability) ** DECAY`, with
/// `elapsed = max(0, (now - last_review).days)`. The clamp cannot bite here
/// because `elapsed_engine_days` is unsigned: the Python layer already applied
/// the study-calendar clamp before calling in.
///
/// Returns `0.0` when `stability` is `None` (a never-reviewed card), matching the
/// reference's `if card.last_review is None or card.stability is None: return 0`.
pub fn retrievability(
    params: &SchedulerParams,
    stability: Option<f64>,
    elapsed_engine_days: u32,
) -> f64 {
    let Some(stability) = stability else {
        return 0.0;
    };
    retrievability_with_factor(
        stability,
        f64::from(elapsed_engine_days),
        params.decay,
        params.factor,
    )
}

/// Retrievability after `elapsed_engine_days` for an explicit decay exponent.
///
/// `decay` is the negative FSRS-6 exponent (`-w[20]`), not the positive weight.
/// Keeping it explicit lets planning code use the decay stored for a card or a
/// target preset without rebuilding a [`SchedulerParams`].
pub fn retrievability_at(stability: f64, elapsed_engine_days: u32, decay: f64) -> f64 {
    retrievability_with_factor(
        stability,
        f64::from(elapsed_engine_days),
        decay,
        factor_for_decay(decay),
    )
}

/// Retrievability after `seconds_elapsed` raw wall-clock seconds at `stability`.
///
/// Uses the same FSRS-6 curve as [`retrievability`], with fractional days
/// computed as `seconds_elapsed / 86_400`. This measures raw elapsed time and
/// does not apply the Python layer's study-calendar clamp. At exact day
/// multiples (`seconds_elapsed == days * 86_400`) the result is bit-for-bit
/// identical to [`retrievability`].
///
/// Returns `0.0` when `stability` is `None` (a never-reviewed card).
pub fn retrievability_seconds(
    params: &SchedulerParams,
    stability: Option<f64>,
    seconds_elapsed: u32,
) -> f64 {
    let Some(stability) = stability else {
        return 0.0;
    };
    retrievability_with_factor(
        stability,
        f64::from(seconds_elapsed) / SECONDS_PER_DAY,
        params.decay,
        params.factor,
    )
}

/// Retrievability after `seconds_elapsed` for an explicit negative decay.
///
/// The seconds-resolution sibling of [`retrievability_at`]; see
/// [`retrievability_seconds`] for the raw-elapsed-time semantics.
pub fn retrievability_at_seconds(stability: f64, seconds_elapsed: u32, decay: f64) -> f64 {
    retrievability_with_factor(
        stability,
        f64::from(seconds_elapsed) / SECONDS_PER_DAY,
        decay,
        factor_for_decay(decay),
    )
}

fn retrievability_with_factor(stability: f64, elapsed_days: f64, decay: f64, factor: f64) -> f64 {
    let base = 1.0 + factor * elapsed_days / stability;
    base.powf(decay)
}

/// Round a pre-rounding interval in days the way Python's `round()` does.
///
/// Trap T1: Python rounds half to **even**; `f64::round()` rounds half away from
/// zero and `as i64` truncates. Neither is acceptable.
fn round_days(raw: f64) -> i64 {
    raw.round_ties_even() as i64
}

/// The next review interval in whole days for a given stability.
///
/// Reference `_next_interval`:
///
/// ```text
/// ivl = (s / FACTOR) * (retention ** (1 / DECAY) - 1)
/// round(ivl)            # Python round: half to even
/// max(ivl, 1)           # at least one day
/// min(ivl, maximum_interval)
/// ```
pub fn next_interval(params: &SchedulerParams, stability: f64) -> u32 {
    next_interval_with_factor(
        stability,
        params.desired_retention,
        params.decay,
        params.factor,
        params.maximum_interval,
    )
}

/// The next review interval for an explicit retention and decay.
///
/// `decay` is the negative FSRS-6 exponent (`-w[20]`). The one-day floor and the
/// `maximum_interval` cap are applied after half-to-even rounding, exactly like
/// the preset-derived [`next_interval`] wrapper.
///
/// # Preconditions
///
/// `stability` must be positive and finite, `desired_retention` strictly inside
/// `(0, 1)`, `decay` a negative finite exponent, and `maximum_interval` at least
/// one day. The preset-derived [`next_interval`] wrapper relies on validated
/// [`SchedulerParams`]; any caller that accepts untrusted input must validate
/// these itself, because an invalid decay (`0`, positive, NaN) makes the formula
/// return a plausible but meaningless interval.
pub fn next_interval_with_decay(
    stability: f64,
    desired_retention: f64,
    decay: f64,
    maximum_interval: u32,
) -> u32 {
    debug_assert!(
        stability.is_finite() && stability > 0.0,
        "stability must be positive and finite"
    );
    debug_assert!(
        desired_retention.is_finite() && desired_retention > 0.0 && desired_retention < 1.0,
        "desired_retention must be strictly between 0 and 1"
    );
    debug_assert!(
        decay.is_finite() && decay < 0.0,
        "decay must be a negative finite exponent"
    );
    debug_assert!(maximum_interval >= 1, "maximum_interval must be at least 1");

    next_interval_with_factor(
        stability,
        desired_retention,
        decay,
        factor_for_decay(decay),
        maximum_interval,
    )
}

fn next_interval_with_factor(
    stability: f64,
    desired_retention: f64,
    decay: f64,
    factor: f64,
    maximum_interval: u32,
) -> u32 {
    let raw = (stability / factor) * (desired_retention.powf(1.0 / decay) - 1.0);

    // `round_days` yields an integer; `max`/`min` then match the reference's
    // `max(ivl, 1)` / `min(ivl, maximum_interval)`.
    let rounded = round_days(raw);
    let clamped = rounded.max(1).min(i64::from(maximum_interval));
    clamped as u32
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_support::default_params;

    fn params() -> SchedulerParams {
        default_params()
    }

    #[test]
    fn clamping_matches_the_reference() {
        assert_eq!(clamp_stability(-1.0), STABILITY_MIN);
        assert_eq!(clamp_stability(0.0005), STABILITY_MIN);
        assert_eq!(clamp_stability(3.0), 3.0);
        assert_eq!(clamp_difficulty(-4.0), MIN_DIFFICULTY);
        assert_eq!(clamp_difficulty(11.0), MAX_DIFFICULTY);
        assert_eq!(clamp_difficulty(5.5), 5.5);
    }

    #[test]
    fn initial_stability_reads_the_matching_weight() {
        let params = params();
        for rating in Rating::ALL {
            let expected = clamp_stability(params.weights[usize::from(rating.as_u8()) - 1]);
            assert_eq!(initial_stability(&params, rating), expected);
        }
        // Default weights: w[0] = 0.212, w[3] = 8.2956.
        assert_eq!(initial_stability(&params, Rating::Again), 0.212);
        assert_eq!(initial_stability(&params, Rating::Easy), 8.2956);
    }

    #[test]
    fn initial_difficulty_clamps_only_when_asked() {
        let params = params();
        // w[4] = 6.4133, w[5] = 0.8334.
        let again = 6.4133 - std::f64::consts::E.powf(0.8334 * 0.0) + 1.0;
        assert_eq!(initial_difficulty(&params, Rating::Again, false), again);
        // 6.4133 - 1 + 1 is inside [1, 10], so clamping changes nothing.
        assert_eq!(initial_difficulty(&params, Rating::Again, true), again);
        assert_eq!(again, 6.4133);

        let easy = 6.4133 - std::f64::consts::E.powf(0.8334 * 3.0) + 1.0;
        assert_eq!(initial_difficulty(&params, Rating::Easy, false), easy);
        // ... while the Easy value is far below the floor.
        assert_eq!(initial_difficulty(&params, Rating::Easy, true), 1.0);
    }

    #[test]
    fn next_difficulty_moves_away_from_the_rating() {
        let params = params();
        let easy = next_difficulty(&params, 5.0, Rating::Easy);
        let good = next_difficulty(&params, 5.0, Rating::Good);
        let again = next_difficulty(&params, 5.0, Rating::Again);
        assert!(
            easy < good,
            "easy {easy} should lower difficulty below {good}"
        );
        assert!(
            again > good,
            "again {again} should raise difficulty above {good}"
        );
        assert!((MIN_DIFFICULTY..=MAX_DIFFICULTY).contains(&easy));
        assert!((MIN_DIFFICULTY..=MAX_DIFFICULTY).contains(&again));
    }

    #[test]
    fn short_term_stability_never_shrinks_on_success() {
        let params = params();
        for rating in [Rating::Hard, Rating::Good, Rating::Easy] {
            let next = short_term_stability(&params, 5.0, rating);
            assert!(next >= 5.0, "{rating:?} shrank stability: {next}");
        }
        // Again has no floor.
        let again = short_term_stability(&params, 5.0, Rating::Again);
        assert!(again < 5.0);
    }

    #[test]
    fn retrievability_of_new_card_is_zero() {
        assert_eq!(retrievability(&params(), None, 10), 0.0);
    }

    #[test]
    fn retrievability_is_about_ninety_percent_at_the_interval() {
        let params = params();
        let interval = next_interval(&params, 10.0) as f64;
        let value = retrievability(&params, Some(10.0), interval as u32);
        assert!((value - 0.9).abs() < 0.01, "r = {value}");
        // Zero elapsed days is certainty.
        let fresh = retrievability(&params, Some(10.0), 0);
        assert!((fresh - 1.0).abs() < 1e-12, "r = {fresh}");
    }

    #[test]
    fn next_interval_is_at_least_one_day_and_respects_the_cap() {
        let mut params = params();
        assert_eq!(next_interval(&params, 0.001), 1);
        params.maximum_interval = 5;
        assert_eq!(next_interval(&params, 10_000.0), 5);
    }

    #[test]
    fn next_interval_rounds_ties_to_even() {
        // Trap T1: 2.5 -> 2, 3.5 -> 4, 0.5 -> 0, 1.5 -> 2. Python's round().
        for (raw, expected) in [
            (2.5_f64, 2_i64),
            (3.5, 4),
            (4.5, 4),
            (1.5, 2),
            (0.5, 0),
            (-0.5, 0),
            (2.4, 2),
            (2.6, 3),
        ] {
            assert_eq!(round_days(raw), expected, "raw {raw}");
        }
        // The same ties are *not* what f64::round() or an `as i64` cast produce.
        assert_ne!(2.5_f64.round() as i64, round_days(2.5));
        assert_eq!(2.9_f64 as i64, 2);
    }

    #[test]
    fn next_interval_with_decay_matches_the_preset_wrapper() {
        let params = params();
        for stability in [0.001, 0.01, 0.1, 0.5, 1.0, 2.5, 10.0, 100.0, 10_000.0] {
            for maximum in [1_u32, 2, 3, 10, 365, 36500] {
                let mut custom = params.clone();
                custom.maximum_interval = maximum;
                assert_eq!(
                    next_interval_with_decay(
                        stability,
                        custom.desired_retention,
                        custom.decay(),
                        maximum,
                    ),
                    next_interval(&custom, stability),
                    "stability {stability}, maximum {maximum}"
                );
            }
        }
    }

    #[test]
    fn next_interval_with_explicit_retention_and_decay() {
        assert_eq!(next_interval_with_decay(10.0, 0.9, -0.2, 36500), 10);
        assert_eq!(next_interval_with_decay(10.0, 0.8, -0.2, 36500), 30);
        assert_eq!(next_interval_with_decay(0.001, 0.9, -0.2, 36500), 1);
        assert_eq!(next_interval_with_decay(1e6, 0.9, -0.2, 365), 365);
    }

    #[test]
    fn retrievability_at_matches_the_preset_wrapper() {
        let params = params();
        for stability in [0.001, 0.1, 1.0, 10.0, 100.0] {
            for elapsed in [0_u32, 1, 2, 10, 365] {
                assert_eq!(
                    retrievability_at(stability, elapsed, params.decay()).to_bits(),
                    retrievability(&params, Some(stability), elapsed).to_bits(),
                    "stability {stability}, elapsed {elapsed}"
                );
            }
        }
    }

    #[test]
    fn retrievability_at_is_one_at_zero_elapsed() {
        for decay in [-0.1, -0.1542, -0.2, -0.5, -0.8] {
            assert_eq!(retrievability_at(10.0, 0, decay), 1.0);
        }
    }

    #[test]
    fn retrievability_seconds_at_whole_days_matches_the_day_api() {
        let params = params();
        for stability in [0.001, 0.1, 1.0, 10.0, 100.0] {
            for days in [0_u32, 1, 7, 365] {
                assert_eq!(
                    retrievability_seconds(&params, Some(stability), days * 86_400).to_bits(),
                    retrievability(&params, Some(stability), days).to_bits(),
                    "stability {stability}, days {days}"
                );
            }
        }
    }

    #[test]
    fn retrievability_seconds_uses_fractional_days() {
        let params = params();
        let half_day = retrievability_seconds(&params, Some(10.0), 43_200);
        assert!(half_day < retrievability(&params, Some(10.0), 0));
        assert!(half_day > retrievability(&params, Some(10.0), 1));

        let expected = retrievability_with_factor(10.0, 0.5, params.decay, params.factor);
        assert_eq!(half_day.to_bits(), expected.to_bits());
    }

    #[test]
    fn retrievability_seconds_of_new_card_is_zero() {
        assert_eq!(retrievability_seconds(&params(), None, 10), 0.0);
    }

    #[test]
    fn retrievability_at_seconds_matches_the_preset_wrapper() {
        let params = params();
        for stability in [0.001, 0.1, 1.0, 10.0, 100.0] {
            for days in [0_u32, 1, 2, 10, 365] {
                assert_eq!(
                    retrievability_at_seconds(stability, days * 86_400, params.decay()).to_bits(),
                    retrievability_seconds(&params, Some(stability), days * 86_400).to_bits(),
                    "stability {stability}, days {days}"
                );
            }
        }
    }

    #[test]
    fn retrievability_at_seconds_is_one_at_zero_elapsed() {
        for decay in [-0.1, -0.1542, -0.2, -0.5, -0.8] {
            assert_eq!(retrievability_at_seconds(10.0, 0, decay), 1.0);
        }
    }

    #[test]
    fn retrievability_seconds_accepts_u32_max() {
        let value = retrievability_seconds(&params(), Some(10.0), u32::MAX);
        assert!((0.0..=1.0).contains(&value), "r = {value}");
    }

    #[test]
    fn forget_stability_is_capped_by_the_short_term_term() {
        let params = params();
        let long = forget_stability(&params, 5.0, 10.0, 0.9);
        let cap = 10.0 / std::f64::consts::E.powf(params.weights[17] * params.weights[18]);
        assert!(long <= cap);
        assert!(long > 0.0);
    }

    #[test]
    fn recall_stability_orders_hard_good_easy() {
        let params = params();
        let hard = recall_stability(&params, 5.0, 10.0, 0.9, Rating::Hard);
        let good = recall_stability(&params, 5.0, 10.0, 0.9, Rating::Good);
        let easy = recall_stability(&params, 5.0, 10.0, 0.9, Rating::Easy);
        assert!(hard < good && good < easy, "{hard} {good} {easy}");
    }

    #[test]
    fn next_stability_clamps_after_the_formula() {
        let params = params();
        let value = next_stability(&params, 10.0, 0.001, 0.0, Rating::Again);
        assert_eq!(value, STABILITY_MIN);
    }
}
