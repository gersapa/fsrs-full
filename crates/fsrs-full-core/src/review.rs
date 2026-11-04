//! The minimal review-log record the optimizer needs.
//!
//! The Python `ReviewLog` domain object carries IDs, datetimes, durations and
//! study days; none of that reaches Rust. This struct is the reduced form used
//! for grouping and ordering.
//!
//! ## Why `sequence` exists
//!
//! The reference orders each card's logs by `(review_time, log.id)` — a total
//! order, because two reviews of the same card cannot share both a timestamp and
//! an ID. Rust never sees `review_time` (trap T15: no `datetime` crosses the
//! boundary) and the Python side does the sorting, but the tiebreak still has to
//! be *expressed* here: `sequence` is the caller's monotonic position for the
//! review, so a caller that has two reviews with the same study-day gap can still
//! order them exactly as Python did. `build_items` consumes already-sorted
//! sequences, so `sequence` is documentation of the contract at this layer rather
//! than a field the fitter reads.

/// One review, reduced to what item construction needs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct ReviewRecord {
    /// Card the review belongs to; reviews are grouped by this.
    pub card_id: i64,
    /// Rating, 1..=4.
    pub rating: u8,
    /// Elapsed study days since the previous review of the same card, i.e. the
    /// `delta_t` the `fsrs` crate wants. `0` means same-day.
    pub delta_t: u32,
    /// Total-order tiebreak for the review within its card, mirroring the
    /// `(review_time, log.id)` sort key Python uses. Lower sorts first.
    pub sequence: u64,
}

impl ReviewRecord {
    /// Build a review record.
    pub fn new(card_id: i64, rating: u8, delta_t: u32, sequence: u64) -> Self {
        Self {
            card_id,
            rating,
            delta_t,
            sequence,
        }
    }

    /// The key a caller sorts a card's reviews by: `(sequence)` ascending.
    ///
    /// Provided so the ordering rule is stated once, next to the field it
    /// describes, instead of being re-derived by every caller.
    pub const fn sort_key(&self) -> u64 {
        self.sequence
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sort_key_is_the_sequence() {
        let record = ReviewRecord::new(7, 3, 2, 42);
        assert_eq!(record.sort_key(), 42);
        assert_eq!(record.card_id, 7);
        assert_eq!(record.rating, 3);
        assert_eq!(record.delta_t, 2);
    }

    #[test]
    fn records_are_comparable_by_value() {
        let a = ReviewRecord::new(1, 1, 0, 0);
        let b = ReviewRecord::new(1, 1, 0, 0);
        assert_eq!(a, b);
    }
}
