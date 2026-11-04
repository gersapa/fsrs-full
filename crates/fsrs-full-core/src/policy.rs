//! Optimization policy: review-count thresholds and the "optimization is due"
//! heuristic.
//!
//! This is application policy, not scheduling math, but it lives here so the
//! Python CLI and the Rust CLI cannot disagree about when optimization is
//! offered. It never reschedules a card.

/// Below this many reviews, fitting a parameter vector is meaningless.
pub const MIN_OPTIMIZATION_REVIEWS: u32 = 400;

/// Above this many reviews, optimization is recommended (not merely allowed).
pub const RECOMMENDED_OPTIMIZATION_REVIEWS: u32 = 1_000;

/// Minimum age of the last run before a re-fit is considered due, in days.
pub const OPTIMIZATION_DUE_DAYS: i64 = 30;

/// The optimizer's verdict for a preset at a point in time.
///
/// Callers persist this; nothing here touches storage.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OptimizationStatus {
    /// Number of reviews available for training.
    pub review_count: u32,
    /// Number of distinct cards those reviews belong to.
    pub card_count: u32,
    /// At least [`MIN_OPTIMIZATION_REVIEWS`] reviews are available.
    pub can_optimize: bool,
    /// At least [`RECOMMENDED_OPTIMIZATION_REVIEWS`] reviews are available.
    pub recommended: bool,
    /// A re-fit is worth running now (see [`optimization_status`]).
    pub is_due: bool,
    /// Reviews accumulated since the last successful run.
    pub reviews_since_last: u32,
    /// Review count at which the next re-fit becomes due.
    pub next_due_at_review_count: u32,
}

/// Evaluate the optimization policy.
///
/// The reference builds a single three-valued state, so the order of the tests is
/// part of the contract:
///
/// ```text
/// if review_count < 400:            "insufficient"
/// elif last is None:                "due"
/// elif count >= 2 * last and age >= 30 days:  "due"
/// else:                             "waiting"
/// ```
///
/// `insufficient` is evaluated **first**, which is why `is_due` is false below
/// 400 reviews even when there has never been a successful run. `recommended` is a
/// separate flag, not a fourth state.
///
/// `last_optimized_days_ago` is the Python `timedelta.days` value (a floor, see
/// trap T3) and is only consulted when a prior run exists. A prior run with an
/// unknown age is treated as not old enough, which is the conservative reading.
pub fn optimization_status(
    review_count: u32,
    card_count: u32,
    last_optimized_at_review_count: Option<u32>,
    last_optimized_days_ago: Option<i64>,
) -> OptimizationStatus {
    let can_optimize = review_count >= MIN_OPTIMIZATION_REVIEWS;
    let recommended = review_count >= RECOMMENDED_OPTIMIZATION_REVIEWS;

    let is_due = match last_optimized_at_review_count {
        // "insufficient" wins over "due": no prior run is only due once the
        // corpus is worth fitting at all.
        None => can_optimize,
        Some(last_review_count) => {
            can_optimize
                && last_optimized_days_ago.is_some_and(|days| days >= OPTIMIZATION_DUE_DAYS)
                && u64::from(review_count) >= 2 * u64::from(last_review_count)
        }
    };

    let (reviews_since_last, next_due_at_review_count) = match last_optimized_at_review_count {
        // Everything accumulated so far is "since the last run" when there has
        // never been one, and a first fit becomes worth running at the minimum
        // review count rather than at a doubled count.
        None => (review_count, MIN_OPTIMIZATION_REVIEWS),
        Some(last_review_count) => (
            review_count.saturating_sub(last_review_count),
            last_review_count.saturating_mul(2),
        ),
    };

    OptimizationStatus {
        review_count,
        card_count,
        can_optimize,
        recommended,
        is_due,
        reviews_since_last,
        next_due_at_review_count,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Status of `review_count` reviews with no prior optimization run.
    fn first_run(review_count: u32) -> OptimizationStatus {
        optimization_status(review_count, 10, None, None)
    }

    /// Status of `review_count` reviews after a run at `last`, `days` ago.
    fn after_run(review_count: u32, last: u32, days: i64) -> OptimizationStatus {
        optimization_status(review_count, 10, Some(last), Some(days))
    }

    #[test]
    fn threshold_boundaries_are_inclusive() {
        assert!(!first_run(399).can_optimize);
        assert!(first_run(400).can_optimize);
        assert!(first_run(401).can_optimize);

        assert!(!first_run(999).recommended);
        assert!(first_run(1_000).recommended);
        assert!(first_run(1_001).recommended);
    }

    #[test]
    fn can_optimize_and_recommended_are_independent_of_prior_runs() {
        let status = after_run(1_200, 500, 90);
        assert!(status.can_optimize);
        assert!(status.recommended);
        assert_eq!(status.review_count, 1_200);
        assert_eq!(status.card_count, 10);
    }

    #[test]
    fn no_prior_run_is_due_only_above_the_minimum() {
        assert!(!first_run(399).is_due);
        assert!(first_run(400).is_due);
        assert!(first_run(5_000).is_due);
    }

    #[test]
    fn a_prior_run_that_is_too_recent_is_not_due() {
        assert!(!after_run(10_000, 400, 29).is_due);
        assert!(after_run(10_000, 400, 30).is_due);
        assert!(after_run(10_000, 400, 31).is_due);
    }

    #[test]
    fn a_prior_run_needs_a_doubled_review_count() {
        assert!(!after_run(799, 400, 365).is_due);
        assert!(after_run(800, 400, 365).is_due);
        assert!(after_run(801, 400, 365).is_due);
    }

    #[test]
    fn insufficient_beats_due_even_with_an_old_prior_run() {
        // 300 reviews after a run at 100: age is fine, doubling is fine, but the
        // corpus is still below the floor, so the state is "insufficient".
        let status = after_run(300, 100, 365);
        assert!(!status.can_optimize);
        assert!(!status.is_due);
    }

    #[test]
    fn a_missing_day_count_is_never_due() {
        let status = optimization_status(10_000, 10, Some(400), None);
        assert!(!status.is_due);
    }

    #[test]
    fn reviews_since_last_saturates() {
        assert_eq!(after_run(500, 400, 10).reviews_since_last, 100);
        assert_eq!(after_run(400, 400, 10).reviews_since_last, 0);
        assert_eq!(after_run(300, 400, 10).reviews_since_last, 0);
        assert_eq!(first_run(700).reviews_since_last, 700);
    }

    #[test]
    fn next_due_count_is_double_the_last_run_or_the_minimum() {
        assert_eq!(
            first_run(700).next_due_at_review_count,
            MIN_OPTIMIZATION_REVIEWS
        );
        assert_eq!(after_run(700, 400, 10).next_due_at_review_count, 800);
        assert_eq!(after_run(700, 1_000, 10).next_due_at_review_count, 2_000);
    }

    #[test]
    fn next_due_count_saturates_instead_of_overflowing() {
        let status = after_run(u32::MAX, u32::MAX - 1, 100);
        assert_eq!(status.next_due_at_review_count, u32::MAX);
    }

    #[test]
    fn a_negative_age_is_not_due() {
        assert!(!after_run(10_000, 400, -1).is_due);
    }

    /// The full truth table for a compact set of (count, last, age) triples.
    #[test]
    fn truth_table() {
        // (review_count, last, days, expected is_due)
        let cases = [
            (0, None, None, false),
            (399, None, None, false),
            (400, None, None, true),
            (1_000, None, None, true),
            (399, Some(100), Some(365), false),
            (400, Some(400), Some(29), false),
            (400, Some(400), Some(30), false),
            (800, Some(400), Some(29), false),
            (800, Some(400), Some(30), true),
            (1_000, Some(500), Some(31), true),
            (999, Some(500), Some(31), false),
            (400, Some(0), Some(30), true),
        ];

        for (count, last, days, expected) in cases {
            let status = optimization_status(count, 1, last, days);
            assert_eq!(
                status.is_due, expected,
                "is_due({count}, {last:?}, {days:?}) should be {expected}"
            );
        }
    }
}
