//! Parameter optimization: `FSRSItem` construction and the call into the `fsrs`
//! training crate.
//!
//! Two details are load-bearing and easy to get wrong:
//!
//! * The `fsrs` dependency is pinned to `=6.6.2`, the exact version bundled by
//!   `fsrs-rs-python 0.9.3`. Anything else invalidates bit-for-bit parity.
//! * `compute_parameters` does **not** seed from the caller's current
//!   parameters. The app passes `current_parameters` to
//!   `FSRS(parameters=...).compute_parameters(...)`, which the binding ignores;
//!   we reproduce that by calling the free function with an all-default input.
//!
//! ## Precision
//!
//! Everything here is `f32`, because that is what the `fsrs` crate trains in and
//! what the Python binding returns (trap T5). Widening to `f64` happens only in
//! the PyO3 layer, where the conversion is lossless. Do not "improve" the fit by
//! going through `f64`.
//!
//! ## What this module is *not*
//!
//! It never reschedules a card, never writes a preset and never touches storage.
//! It turns review history into a parameter vector; persisting that vector is the
//! caller's job.

use fsrs::{ComputeParametersInput, FSRSItem, FSRSReview};

use crate::error::{FsrsError, FsrsResult};
use crate::policy::MIN_OPTIMIZATION_REVIEWS;

/// The number of parameters FSRS-6 has, `w[0]` ..= `w[20]`.
///
/// The reference adapter refuses to hand back anything else (section 4 of
/// `docs/plans/optimizer-reference.md`), so the check lives here as well.
pub const EXPECTED_PARAMETER_COUNT: usize = 21;

/// Build the training set from per-card `(rating, delta_t)` sequences.
///
/// This is a direct transcription of the reference adapter's
/// `build_fsrs_items`; the structure is deliberate and must not be "tidied":
///
/// * the review list accumulates **across the whole card**, so successive
///   snapshots are nested prefixes, not disjoint windows;
/// * a snapshot is emitted **after** appending the review whose `delta_t > 0`,
///   and that review is part of the snapshot;
/// * no item is emitted for a card whose reviews are all same-day;
/// * the emitted items are filtered afterwards to those with at least one
///   long-term review (which the rule above already guarantees, but the
///   reference filters and so do we);
/// * item order is input order. Card identity never enters the fit, but the
///   *order* of the item list does influence training, so sorting here would
///   break bit-for-bit parity.
pub fn build_items(sequences: &[Vec<(u8, u32)>]) -> FsrsResult<Vec<FSRSItem>> {
    let mut items: Vec<FSRSItem> = Vec::new();

    for sequence in sequences {
        let mut reviews: Vec<FSRSReview> = Vec::with_capacity(sequence.len());
        for &(rating, delta_t) in sequence {
            reviews.push(FSRSReview {
                rating: u32::from(rating),
                delta_t,
            });
            if delta_t > 0 {
                items.push(FSRSItem {
                    reviews: reviews.clone(),
                });
            }
        }
    }

    items.retain(|item| item.long_term_review_cnt() > 0);
    Ok(items)
}

/// Fit a 21-parameter vector to the given items.
///
/// Returns `f32` values, because that is what the `fsrs` crate trains in and what
/// the reference binding returns; the Python layer widens them to `float`
/// losslessly (`f32 -> f64` is exact).
///
/// The `ComputeParametersInput` is built exactly as `fsrs-rs-python 0.9.3`
/// builds it: `card_ids: None`, `progress: None`, `training_config: None`, and no
/// seeding from previously known parameters (trap T6).
///
/// No guards live here: this is the raw crate call, which happily returns
/// [`DEFAULT_PARAMETERS`] for a corpus too small to train on. Use
/// [`optimize_parameters`] when the caller's history came from users.
pub fn compute_parameters(
    items: Vec<FSRSItem>,
    enable_short_term: bool,
    num_relearning_steps: Option<usize>,
) -> FsrsResult<Vec<f32>> {
    let input = ComputeParametersInput {
        train_set: items,
        card_ids: None,
        progress: None,
        enable_short_term,
        num_relearning_steps,
        training_config: None,
    };

    // `fsrs` reports failure as `FSRSError`; keep its rendered text so the caller
    // can surface it unchanged rather than inventing a second vocabulary.
    fsrs::compute_parameters(input).map_err(|error| FsrsError::Optimizer(error.to_string()))
}

/// Reject a history that is too short to fit, with the reference's message.
///
/// `review_count` is the number of review logs supplied, i.e. the sum of the
/// sequence lengths; every log contributes exactly one review to the training
/// set, so this is the reference's `len(logs)`.
pub fn require_minimum_reviews(review_count: usize) -> FsrsResult<()> {
    if review_count < MIN_OPTIMIZATION_REVIEWS as usize {
        return Err(FsrsError::Optimizer(format!(
            "{review_count} reviews; at least {MIN_OPTIMIZATION_REVIEWS} are required"
        )));
    }
    Ok(())
}

/// Reject a history whose reviews are all on the same study day.
///
/// Without a positive gap there is no long-term review, so `fsrs` would have
/// nothing to fit and would return its defaults; the reference adapter raises
/// instead, and so do we.
pub fn require_long_term_items(items: &[FSRSItem]) -> FsrsResult<()> {
    if items.is_empty() {
        return Err(FsrsError::Optimizer(
            "no reviews span more than one study day, so no long-term fit is possible".to_owned(),
        ));
    }
    Ok(())
}

/// Reject a parameter vector that is not FSRS-6 shaped.
///
/// `fsrs` 6.6.2 always returns 21 values, so this is a guard against a future
/// crate upgrade silently changing the shape, not against today's behaviour.
pub fn require_expected_parameter_count(parameters: &[f32]) -> FsrsResult<()> {
    if parameters.len() != EXPECTED_PARAMETER_COUNT {
        return Err(FsrsError::Optimizer(format!(
            "optimizer returned {} parameters, expected {EXPECTED_PARAMETER_COUNT}",
            parameters.len()
        )));
    }
    Ok(())
}

/// Fit parameters from per-card `(rating, delta_t)` sequences, guards included.
///
/// This mirrors the reference adapter's `optimize_parameters` step for step:
///
/// 1. fewer than [`MIN_OPTIMIZATION_REVIEWS`] reviews is an error;
/// 2. a corpus with no positive gap is an error;
/// 3. the fit runs;
/// 4. a result that is not [`EXPECTED_PARAMETER_COUNT`] long is an error.
///
/// `card_count` is *not* computed here — it belongs to the caller, which owns the
/// logs and their IDs.
pub fn optimize_parameters(
    sequences: &[Vec<(u8, u32)>],
    enable_short_term: bool,
    num_relearning_steps: Option<usize>,
) -> FsrsResult<Vec<f32>> {
    let review_count: usize = sequences.iter().map(Vec::len).sum();
    require_minimum_reviews(review_count)?;

    let items = build_items(sequences)?;
    require_long_term_items(&items)?;

    let parameters = compute_parameters(items, enable_short_term, num_relearning_steps)?;
    require_expected_parameter_count(&parameters)?;
    Ok(parameters)
}

#[cfg(test)]
mod tests {
    use super::*;

    use fsrs::DEFAULT_PARAMETERS;

    /// The exact example from the reference adapter's docstring.
    fn snapshot_example() -> Vec<Vec<(u8, u32)>> {
        vec![vec![(3, 0), (4, 0), (3, 1), (3, 3)]]
    }

    #[test]
    fn emits_one_snapshot_per_positive_gap() {
        let items = build_items(&snapshot_example()).expect("item construction cannot fail");
        assert_eq!(items.len(), 2);
        assert_eq!(items[0].long_term_review_cnt(), 1);
        assert_eq!(items[1].long_term_review_cnt(), 2);
    }

    #[test]
    fn snapshots_are_nested_prefixes_including_the_closing_review() {
        let items = build_items(&snapshot_example()).expect("item construction cannot fail");
        assert_eq!(
            items[0].reviews,
            vec![
                FSRSReview {
                    rating: 3,
                    delta_t: 0
                },
                FSRSReview {
                    rating: 4,
                    delta_t: 0
                },
                FSRSReview {
                    rating: 3,
                    delta_t: 1
                },
            ]
        );
        assert_eq!(
            items[1].reviews,
            vec![
                FSRSReview {
                    rating: 3,
                    delta_t: 0
                },
                FSRSReview {
                    rating: 4,
                    delta_t: 0
                },
                FSRSReview {
                    rating: 3,
                    delta_t: 1
                },
                FSRSReview {
                    rating: 3,
                    delta_t: 3
                },
            ]
        );
    }

    #[test]
    fn a_card_with_only_same_day_reviews_emits_nothing() {
        let items = build_items(&[vec![(3, 0), (3, 0), (3, 0)]]).expect("cannot fail");
        assert!(items.is_empty());
    }

    #[test]
    fn card_order_is_input_order_and_items_are_not_sorted() {
        let items =
            build_items(&[vec![(4, 5)], vec![(1, 7)], vec![(2, 0), (3, 2)]]).expect("cannot fail");
        let ratings: Vec<u32> = items
            .iter()
            .map(|item| item.reviews.last().expect("non-empty").rating)
            .collect();
        assert_eq!(ratings, vec![4, 1, 3]);
    }

    #[test]
    fn a_single_long_gap_still_produces_one_item() {
        let items = build_items(&[vec![(3, 0), (3, 36500)]]).expect("cannot fail");
        assert_eq!(items.len(), 1);
        assert_eq!(items[0].long_term_review_cnt(), 1);
    }

    #[test]
    fn too_few_reviews_is_rejected_with_the_reference_message() {
        let sequences = vec![vec![(3, 0); 399]];
        let error = optimize_parameters(&sequences, true, None).expect_err("399 is too few");
        assert_eq!(
            error.to_string(),
            "optimizer failed: 399 reviews; at least 400 are required"
        );
    }

    #[test]
    fn exactly_four_hundred_reviews_pass_the_count_guard() {
        // All same-day, so the next guard trips instead: this proves the count
        // guard accepted 400 rather than merely failing later.
        let sequences = vec![vec![(3, 0); 400]];
        let error = optimize_parameters(&sequences, true, None).expect_err("no positive gap");
        assert_eq!(
            error.to_string(),
            "optimizer failed: no reviews span more than one study day, so no long-term fit is \
             possible"
        );
    }

    #[test]
    fn same_day_only_corpus_is_rejected() {
        let sequences = vec![vec![(3, 0); 500], vec![(2, 0); 100]];
        let error = optimize_parameters(&sequences, true, None).expect_err("no positive gap");
        assert!(error
            .to_string()
            .contains("no reviews span more than one study day"));
    }

    #[test]
    fn a_wrong_length_parameter_vector_is_rejected() {
        let error = require_expected_parameter_count(&[0.0; 20]).expect_err("20 is not 21");
        assert_eq!(
            error.to_string(),
            "optimizer failed: optimizer returned 20 parameters, expected 21"
        );
        assert!(require_expected_parameter_count(&DEFAULT_PARAMETERS).is_ok());
    }

    #[test]
    fn a_corpus_too_small_to_train_returns_the_crate_defaults() {
        // Fewer than 8 training items short-circuits inside `fsrs`; the values
        // must be its defaults, not an error, because that is what
        // `fsrs-rs-python` returns for the same input.
        let items = build_items(&[vec![(3, 0), (3, 2)], vec![(4, 0), (4, 5)]])
            .expect("item construction cannot fail");
        assert_eq!(items.len(), 2);
        let parameters = compute_parameters(items, true, None).expect("crate accepts this");
        assert_eq!(parameters, DEFAULT_PARAMETERS.to_vec());
    }

    #[test]
    fn empty_input_builds_no_items() {
        assert!(build_items(&[]).expect("cannot fail").is_empty());
    }
}
