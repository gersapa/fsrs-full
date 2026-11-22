//! Interval fuzzing: range computation and the draw itself.
//!
//! `py-fsrs` calls Python's `random.random()`. We deliberately do **not**
//! reproduce MT19937: the native review accepts an injectable `fuzz_draw`, so the
//! parity harness can feed the same number to both implementations while
//! production uses the crate RNG.
//!
//! The *range* is not random and must match `_get_fuzz_range` exactly, including
//! its round-half-to-even rounding.

use rand::Rng as _;

use crate::params::FUZZ_RANGES;

/// Microseconds in one day. Intervals cross the boundary as this unit.
pub const DAY_US: i64 = 86_400_000_000;

/// Interval lengths, in whole days, that fuzzing does not touch.
///
/// `py-fsrs` tests `interval.days < 2.5`; `interval.days` is an integer, so the
/// predicate is `<= 2`. Expressed against the exclusive bound to keep the
/// arithmetic in integers.
const FUZZ_MIN_DAYS: i64 = 3;

/// The inclusive `(low, high)` fuzz bounds for an interval, in days.
///
/// Mirrors `py-fsrs` `Scheduler._get_fuzz_range`:
///
/// ```text
/// delta = 1.0
/// for (start, end, factor) in FUZZ_RANGES:
///     delta += factor * max(min(float(day), end) - start, 0.0)
/// low  = max(2, round(day - delta))
/// high = min(round(day + delta), maximum_interval)
/// low  = min(low, high)
/// ```
///
/// Intervals below 2.5 days are never fuzzed, so the caller's early exit is
/// reproduced here as `(day, day)` (see [`apply_fuzz`]).
pub fn fuzz_range(interval_days: i64, maximum_interval: u32) -> (i64, i64) {
    if interval_days < FUZZ_MIN_DAYS {
        return (interval_days, interval_days);
    }

    let mut delta = 1.0_f64;
    for (start, end, factor) in FUZZ_RANGES {
        delta += factor * ((interval_days as f64).min(end) - start).max(0.0);
    }

    let mut min_ivl = (interval_days as f64 - delta).round_ties_even() as i64;
    let mut max_ivl = (interval_days as f64 + delta).round_ties_even() as i64;

    // Keep both ends inside the schedulable window, in the reference's order.
    min_ivl = min_ivl.max(2);
    max_ivl = max_ivl.min(i64::from(maximum_interval));
    min_ivl = min_ivl.min(max_ivl);

    (min_ivl, max_ivl)
}

/// Inclusive `(low, high)` fuzz bounds for an interval, using the previous
/// interval as a lower-bound constraint.
///
/// This is FSRS Helper's `utils.get_fuzz_range`, not [`fuzz_range`]:
///
/// * delta is computed from the **original** interval;
/// * the centre interval is capped to `maximum_interval` before rounding;
/// * there is no `< 3` early exit;
/// * when the interval grows past `last_interval_days`, the low bound is raised
///   to `last_interval_days + 1`;
/// * both ends use round-half-to-even.
///
/// Load balancing and sibling dispersion use these bounds as candidate
/// intervals; [`apply_fuzz`] remains the py-fsrs draw path and may reach
/// `high + 1`.
pub fn fuzz_bounds(
    interval_days: i64,
    last_interval_days: i64,
    maximum_interval: u32,
) -> (i64, i64) {
    let mut delta = 1.0_f64;
    for (start, end, factor) in FUZZ_RANGES {
        delta += factor * ((interval_days as f64).min(end) - start).max(0.0);
    }

    let maximum_interval = i64::from(maximum_interval);
    let interval = interval_days.min(maximum_interval);
    let mut min_ivl = (interval as f64 - delta).round_ties_even() as i64;
    let mut max_ivl = (interval as f64 + delta).round_ties_even() as i64;

    min_ivl = min_ivl.max(2);
    max_ivl = max_ivl.min(maximum_interval);
    if interval > last_interval_days {
        min_ivl = min_ivl.max(last_interval_days + 1);
    }
    min_ivl = min_ivl.min(max_ivl);

    (min_ivl, max_ivl)
}

/// Apply fuzzing to an interval in whole days.
///
/// `draw` is the uniform sample in `[0, 1)`; `None` means "use the crate RNG".
/// The result is rounded half-to-even and clamped to `maximum_interval`, exactly
/// like the reference's `min(round(fuzzed), maximum_interval)`.
///
/// An interval below 2.5 days is returned unchanged, because `py-fsrs` returns
/// `interval` before drawing a random number at all.
pub fn apply_fuzz(interval_days: i64, maximum_interval: u32, draw: Option<f64>) -> i64 {
    if interval_days < FUZZ_MIN_DAYS {
        return interval_days;
    }

    let (low, high) = fuzz_range(interval_days, maximum_interval);
    let draw = draw.unwrap_or_else(|| rand::rng().random::<f64>());

    // `random() * (high - low + 1) + low`, in the reference's order.
    let width = (high - low + 1) as f64;
    let fuzzed = draw * width + low as f64;
    let rounded = fuzzed.round_ties_even() as i64;

    rounded.min(i64::from(maximum_interval))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The reference `_get_fuzzed_interval`, transcribed straight from
    /// `fsrs/scheduler.py` (including its early exit) so the Rust version has
    /// something concrete to be wrong against.
    fn reference_range(interval_days: i64, maximum_interval: u32) -> (i64, i64) {
        if interval_days < 3 {
            return (interval_days, interval_days);
        }
        let mut delta = 1.0_f64;
        for (start, end, factor) in FUZZ_RANGES {
            delta += factor * ((interval_days as f64).min(end) - start).max(0.0);
        }
        let mut min_ivl = (interval_days as f64 - delta).round_ties_even() as i64;
        let mut max_ivl = (interval_days as f64 + delta).round_ties_even() as i64;
        min_ivl = min_ivl.max(2);
        max_ivl = max_ivl.min(i64::from(maximum_interval));
        min_ivl = min_ivl.min(max_ivl);
        (min_ivl, max_ivl)
    }

    /// FSRS Helper `utils.get_fuzz_range`, transcribed for the new primitive.
    fn reference_bounds(
        interval_days: i64,
        last_interval_days: i64,
        maximum_interval: i64,
    ) -> (i64, i64) {
        let mut delta = 1.0_f64;
        for (start, end, factor) in FUZZ_RANGES {
            delta += factor * ((interval_days as f64).min(end) - start).max(0.0);
        }
        let interval = interval_days.min(maximum_interval);
        let mut min_ivl = (interval as f64 - delta).round_ties_even() as i64;
        let mut max_ivl = (interval as f64 + delta).round_ties_even() as i64;
        min_ivl = min_ivl.max(2);
        max_ivl = max_ivl.min(maximum_interval);
        if interval > last_interval_days {
            min_ivl = min_ivl.max(last_interval_days + 1);
        }
        min_ivl = min_ivl.min(max_ivl);
        (min_ivl, max_ivl)
    }

    #[test]
    fn short_intervals_are_not_fuzzed() {
        for day in 0..3 {
            assert_eq!(apply_fuzz(day, 365, Some(0.99)), day);
            assert_eq!(fuzz_range(day, 365), (day, day));
        }
    }

    #[test]
    fn range_is_symmetric_around_the_interval_for_midsize_values() {
        // day = 100: delta = 1 + 0.15*4.5 + 0.1*13 + 0.05*80 = 6.975
        let (low, high) = fuzz_range(100, 36500);
        assert_eq!(low, 93);
        assert_eq!(high, 107);
    }

    #[test]
    fn range_never_goes_below_two() {
        let (low, high) = fuzz_range(3, 36500);
        assert_eq!(low, 2, "low is clamped to 2");
        assert!(high >= low);
    }

    #[test]
    fn range_never_exceeds_the_maximum_interval() {
        for maximum in [1_u32, 2, 5, 30, 365] {
            for day in 3..200 {
                let (low, high) = fuzz_range(day, maximum);
                assert!(
                    high <= i64::from(maximum),
                    "day {day} max {maximum} -> {high}"
                );
                assert!(low <= high);
                // `low` is only clamped to 2 when the window has room for it.
                if high >= 2 {
                    assert!(low >= 2, "day {day} max {maximum}");
                }
            }
        }
    }

    #[test]
    fn range_matches_the_transcribed_reference() {
        for maximum in [30_u32, 365, 36500] {
            for day in 0..2000 {
                assert_eq!(
                    fuzz_range(day, maximum),
                    reference_range(day, maximum),
                    "day {day} max {maximum}"
                );
            }
        }
    }

    #[test]
    fn fuzz_bounds_matches_fsrs_helper_get_fuzz_range() {
        for maximum in [1_u32, 2, 10, 365, 36500] {
            for interval in 0..=500 {
                let mut lasts = vec![0, 1, 2, 3, 5, 10, 50, 100];
                for delta in [-1, 0, 1] {
                    let candidate = interval + delta;
                    if candidate >= 0 {
                        lasts.push(candidate);
                    }
                }
                lasts.sort_unstable();
                lasts.dedup();
                for last in lasts {
                    assert_eq!(
                        fuzz_bounds(interval, last, maximum),
                        reference_bounds(interval, last, i64::from(maximum)),
                        "interval {interval}, last {last}, max {maximum}"
                    );
                }
            }
        }
    }

    #[test]
    fn fuzz_bounds_edge_values() {
        assert_eq!(fuzz_bounds(0, 0, 36500), (1, 1));
        assert_eq!(fuzz_bounds(1, 0, 36500), (2, 2));
        assert_eq!(fuzz_bounds(2, 0, 36500), (2, 3));
        assert_eq!(fuzz_bounds(3, 0, 36500), (2, 4));
        assert_eq!(fuzz_bounds(10, 9, 36500), (10, 12));
        assert_eq!(fuzz_bounds(10, 10, 36500), (8, 12));
        assert_eq!(fuzz_bounds(100, 10, 5), (2, 5));
        assert_eq!(fuzz_bounds(4, 4, 36500), (3, 5));
    }

    #[test]
    fn fuzz_bounds_is_not_fuzz_range_for_short_intervals() {
        // The helper range has no `< 3` early exit and raises low when the
        // interval grows past the previous one.
        assert_eq!(fuzz_range(2, 365), (2, 2));
        assert_eq!(fuzz_bounds(2, 0, 365), (2, 3));
        assert_eq!(fuzz_bounds(10, 9, 365), (10, 12));
        assert_eq!(fuzz_bounds(10, 10, 365), (8, 12));
    }

    #[test]
    fn injected_draw_selects_a_value_inside_the_reachable_window() {
        for day in [3_i64, 7, 10, 30, 100, 400] {
            let (low, high) = fuzz_range(day, 36500);
            // `random() * (high - low + 1) + low` reaches `high + 1` when the draw
            // rounds up, so `high + 1` is genuinely reachable. This is py-fsrs
            // behaviour, reproduced deliberately (see the next test).
            let reachable_high = high + 1;
            for draw in [0.0_f64, 0.25, 0.5, 0.75, 0.999_999] {
                let value = apply_fuzz(day, 36500, Some(draw));
                assert!(
                    (low..=reachable_high).contains(&value),
                    "day {day} draw {draw} -> {value} outside [{low}, {reachable_high}]"
                );
            }
            // A draw of exactly 0.0 is the lowest sample.
            assert_eq!(apply_fuzz(day, 36500, Some(0.0)), low);
        }
    }

    #[test]
    fn a_draw_close_to_one_can_reach_one_past_the_high_bound() {
        // py-fsrs: `min(round(random() * (high - low + 1) + low), maximum_interval)`.
        // With low=2 and high=4, a draw near 1.0 rounds to 5 == high + 1; the only
        // clamp is the maximum interval. Deliberately not "fixed" here.
        assert_eq!(fuzz_range(3, 36500), (2, 4));
        assert_eq!(apply_fuzz(3, 36500, Some(0.999_999)), 5);
        // ... and the maximum interval is what stops it.
        assert_eq!(apply_fuzz(3, 4, Some(0.999_999)), 4);
    }

    #[test]
    fn fuzzed_value_is_clamped_to_the_maximum_interval() {
        for maximum in [2_u32, 3, 10] {
            for day in [3_i64, 5, 12] {
                let value = apply_fuzz(day, maximum, Some(0.5));
                assert!(
                    value <= i64::from(maximum),
                    "day {day} max {maximum} -> {value}"
                );
            }
        }
    }

    #[test]
    fn crate_rng_stays_inside_the_reachable_window() {
        for day in [3_i64, 10, 50, 400] {
            let (low, high) = fuzz_range(day, 36500);
            for _ in 0..200 {
                let value = apply_fuzz(day, 36500, None);
                assert!((low..=high + 1).contains(&value));
            }
        }
    }
}
