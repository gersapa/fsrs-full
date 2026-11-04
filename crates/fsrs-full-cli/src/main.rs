//! Batch command-line interface for the FSRS Full core.
//!
//! `optimize` and `status` read the same JSONL review export as the Python
//! `fsrs-full` entry point and answer the same questions from the same Rust
//! core, so the two binaries produce identical parameters and identical policy
//! verdicts. Neither applies a fit: the vector is reported, never persisted, and
//! no card is rescheduled.
//!
//! ## Input schema
//!
//! One JSON object per line:
//!
//! ```json
//! {"card_id": 7, "rating": 3, "review_time": "2026-01-01T09:00:00Z",
//!  "elapsed_study_days": 4, "duration_ms": 1200}
//! ```
//!
//! `card_id` is an integer, `rating` is `1..=4`, `review_time` is ISO-8601
//! (naive timestamps are read as UTC) and `duration_ms` is optional and never
//! read by the fit.
//!
//! ## Ordering
//!
//! The Python adapter sorts a card's logs by `(review_time, log.id)`. An export
//! file has no log UUID, so both CLIs fall back to `(review_time, line order)` --
//! a total order, because each row has one position in the file.
//!
//! ## Exit codes
//!
//! `0` success, `1` insufficient history, `2` invalid input, `3` unavailable
//! dependency (never produced here: this binary has no optional imports).

use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

use chrono::{DateTime, NaiveDate, NaiveDateTime};
use clap::{Parser, Subcommand, ValueEnum};
use fsrs_full_core::optimizer::optimize_parameters;
use fsrs_full_core::policy::{optimization_status, OptimizationStatus, MIN_OPTIMIZATION_REVIEWS};
use serde::Deserialize;

const EXIT_OK: u8 = 0;
const EXIT_INSUFFICIENT_HISTORY: u8 = 1;
const EXIT_INVALID_INPUT: u8 = 2;

/// `py-fsrs 6.3.2`'s `DEFAULT_PARAMETERS`, as `f64`.
///
/// `fsrs::DEFAULT_PARAMETERS` carries the same vector in `f32`; widening it back
/// to `f64` is lossy in the last bits (`0.212` becomes `0.21199999749660492`), so
/// the literals are kept here. That keeps this CLI's `previous_parameters` output
/// identical to the Python CLI's, which is the point of having two front ends.
const DEFAULT_WEIGHTS: [f64; 21] = [
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796, 1.4835,
    0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
];

/// Print/write format for `optimize` and `status`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, ValueEnum)]
enum Format {
    /// Human-readable `key: value` lines.
    Text,
    /// A JSON object with sorted keys.
    Json,
}

/// Batch CLI for the FSRS-6 core.
#[derive(Debug, Parser)]
#[command(
    name = "fsrs-full-cli",
    version,
    about = "FSRS-6 parameter optimization and status, without Python",
    long_about = None
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Fit the 21 FSRS-6 weights from a JSONL review export.
    Optimize {
        /// JSONL review export.
        #[arg(long, value_name = "FILE")]
        logs: PathBuf,
        /// Label echoed in the output; the file has no presets.
        #[arg(long, value_name = "ID")]
        preset: Option<String>,
        /// JSON array of the 21 weights currently in use (for the diff).
        #[arg(long = "current-params", value_name = "FILE")]
        current_params: Option<PathBuf>,
        /// Write the result to FILE; `-` or omitted means stdout.
        #[arg(long, value_name = "FILE")]
        output: Option<String>,
        /// Output format.
        #[arg(long, value_enum, default_value_t = Format::Text)]
        format: Format,
        /// Review count at the last successful run.
        #[arg(long = "last-review-count", value_name = "N")]
        last_review_count: Option<u32>,
        /// Days since the last successful run.
        #[arg(long = "days-since-last", value_name = "N")]
        days_since_last: Option<i64>,
    },
    /// Report whether an optimization can run, is recommended and is due.
    Status {
        /// JSONL review export.
        #[arg(long, value_name = "FILE")]
        logs: PathBuf,
        /// Label echoed in the output; the file has no presets.
        #[arg(long, value_name = "ID")]
        preset: Option<String>,
        /// Write the result to FILE; `-` or omitted means stdout.
        #[arg(long, value_name = "FILE")]
        output: Option<String>,
        /// Output format.
        #[arg(long, value_enum, default_value_t = Format::Text)]
        format: Format,
        /// Review count at the last successful run.
        #[arg(long = "last-review-count", value_name = "N")]
        last_review_count: Option<u32>,
        /// Days since the last successful run.
        #[arg(long = "days-since-last", value_name = "N")]
        days_since_last: Option<i64>,
    },
}

/// Why a command could not finish, mapped to a process exit code by [`main`].
#[derive(Debug)]
enum CliError {
    /// Unreadable file, malformed row, bad flag value: exit code 2.
    Input(String),
    /// Too little review history to fit: exit code 1.
    Insufficient(String),
}

/// One parsed review row.
#[derive(Debug, Clone, Copy)]
struct Review {
    card_id: i64,
    rating: u8,
    time: NaiveDateTime,
    delta_t: u32,
    /// Position in the file; the tiebreak when two reviews share an instant.
    line: usize,
}

/// The JSON shape of one line. Unknown keys are ignored so an exporter can add
/// fields without breaking the CLI.
#[derive(Debug, Deserialize)]
struct RawRow {
    card_id: i64,
    rating: u8,
    review_time: String,
    elapsed_study_days: u32,
    #[serde(default)]
    #[allow(dead_code)]
    duration_ms: Option<u32>,
}

fn main() -> ExitCode {
    match run(Cli::parse()) {
        Ok(code) => ExitCode::from(code),
        Err(CliError::Input(message)) => {
            eprintln!("fsrs-full-cli: {message}");
            ExitCode::from(EXIT_INVALID_INPUT)
        }
        Err(CliError::Insufficient(message)) => {
            eprintln!("fsrs-full-cli: {message}");
            ExitCode::from(EXIT_INSUFFICIENT_HISTORY)
        }
    }
}

fn run(cli: Cli) -> Result<u8, CliError> {
    match cli.command {
        Command::Optimize {
            logs,
            preset,
            current_params,
            output,
            format,
            last_review_count,
            days_since_last,
        } => optimize(
            &logs,
            preset.as_deref(),
            current_params.as_deref(),
            output.as_deref(),
            format,
            last_review_count,
            days_since_last,
        ),
        Command::Status {
            logs,
            preset,
            output,
            format,
            last_review_count,
            days_since_last,
        } => status(
            &logs,
            preset.as_deref(),
            output.as_deref(),
            format,
            last_review_count,
            days_since_last,
        ),
    }
}

// --------------------------------------------------------------------------- //
// Input
// --------------------------------------------------------------------------- //

/// Strip serde's own " at line 1 column N" suffix: we report the file line.
fn serde_message(error: &serde_json::Error) -> String {
    let rendered = error.to_string();
    rendered
        .split(" at line ")
        .next()
        .unwrap_or(&rendered)
        .to_owned()
}

/// Parse an ISO-8601 timestamp into a UTC-naive instant for ordering.
///
/// Accepts an offset (`Z`, `+02:00`), a bare date-time with or without seconds,
/// and a bare date. A timestamp without an offset is read as UTC, matching the
/// Python CLI.
fn parse_timestamp(text: &str) -> Option<NaiveDateTime> {
    if let Ok(datetime) = DateTime::parse_from_rfc3339(text) {
        return Some(datetime.naive_utc());
    }
    for format in ["%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%d %H:%M:%S%.f"] {
        if let Ok(datetime) = NaiveDateTime::parse_from_str(text, format) {
            return Some(datetime);
        }
    }
    for format in ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"] {
        if let Ok(datetime) = NaiveDateTime::parse_from_str(text, format) {
            return Some(datetime);
        }
    }
    NaiveDate::parse_from_str(text, "%Y-%m-%d")
        .ok()
        .and_then(|date| date.and_hms_opt(0, 0, 0))
}

fn read_reviews(path: &Path) -> Result<Vec<Review>, CliError> {
    let text = fs::read_to_string(path)
        .map_err(|error| CliError::Input(format!("cannot read {}: {error}", path.display())))?;
    // Tolerate a byte-order mark added by spreadsheet exports; the Python CLI
    // reads with `utf-8-sig` for the same reason.
    let text = text.strip_prefix('\u{feff}').unwrap_or(&text);

    let mut reviews = Vec::new();
    for (index, line) in text.lines().enumerate() {
        let number = index + 1;
        if line.trim().is_empty() {
            continue;
        }
        let row: RawRow = serde_json::from_str(line).map_err(|error| {
            CliError::Input(format!(
                "{}: line {number}: {}",
                path.display(),
                serde_message(&error)
            ))
        })?;

        if row.card_id < 0 {
            return Err(CliError::Input(format!(
                "{}: line {number}: field 'card_id' must be non-negative",
                path.display()
            )));
        }
        if !(1..=4).contains(&row.rating) {
            return Err(CliError::Input(format!(
                "{}: line {number}: field 'rating' must be between 1 and 4",
                path.display()
            )));
        }
        let time = parse_timestamp(&row.review_time).ok_or_else(|| {
            CliError::Input(format!(
                "{}: line {number}: field 'review_time' is not a valid ISO-8601 timestamp",
                path.display()
            ))
        })?;

        reviews.push(Review {
            card_id: row.card_id,
            rating: row.rating,
            time,
            delta_t: row.elapsed_study_days,
            line: number,
        });
    }
    Ok(reviews)
}

/// Group reviews per card, first-seen order, each card ordered by time then line.
///
/// The grouping matches the Python adapter exactly; item *snapshots* are then
/// built by [`optimize_parameters`], so there is one implementation of the
/// cumulative-prefix rule.
fn sequences(reviews: &[Review]) -> (Vec<Vec<(u8, u32)>>, usize) {
    let mut positions: HashMap<i64, usize> = HashMap::new();
    let mut groups: Vec<Vec<Review>> = Vec::new();

    for review in reviews {
        let position = *positions.entry(review.card_id).or_insert_with(|| {
            groups.push(Vec::new());
            groups.len() - 1
        });
        groups[position].push(*review);
    }

    let sequences = groups
        .iter_mut()
        .map(|group| {
            group.sort_by_key(|review| (review.time, review.line));
            group
                .iter()
                .map(|review| (review.rating, review.delta_t))
                .collect()
        })
        .collect();

    (sequences, groups.len())
}

fn count_as_u32(count: usize) -> u32 {
    u32::try_from(count).unwrap_or(u32::MAX)
}

// --------------------------------------------------------------------------- //
// Output
// --------------------------------------------------------------------------- //

fn emit(text: &str, output: Option<&str>) -> Result<(), CliError> {
    let body = if text.ends_with('\n') {
        text.to_owned()
    } else {
        format!("{text}\n")
    };
    match output {
        None | Some("-") => {
            print!("{body}");
            Ok(())
        }
        Some(path) => fs::write(path, body)
            .map_err(|error| CliError::Input(format!("cannot write {path}: {error}"))),
    }
}

fn status_value(status: &OptimizationStatus) -> serde_json::Value {
    serde_json::json!({
        "review_count": status.review_count,
        "card_count": status.card_count,
        "can_optimize": status.can_optimize,
        "recommended": status.recommended,
        "is_due": status.is_due,
        "reviews_since_last": status.reviews_since_last,
        "next_due_at_review_count": status.next_due_at_review_count,
    })
}

fn bool_text(value: bool) -> &'static str {
    if value {
        "true"
    } else {
        "false"
    }
}

fn status_lines(status: &OptimizationStatus, indent: &str) -> Vec<String> {
    vec![
        format!("{indent}review_count: {}", status.review_count),
        format!("{indent}card_count: {}", status.card_count),
        format!("{indent}can_optimize: {}", bool_text(status.can_optimize)),
        format!("{indent}recommended: {}", bool_text(status.recommended)),
        format!("{indent}is_due: {}", bool_text(status.is_due)),
        format!("{indent}reviews_since_last: {}", status.reviews_since_last),
        format!(
            "{indent}next_due_at_review_count: {}",
            status.next_due_at_review_count
        ),
    ]
}

fn parameter_lines(parameters: &[f64]) -> Vec<String> {
    parameters
        .iter()
        .enumerate()
        .map(|(index, value)| format!("  w[{index}] = {value}"))
        .collect()
}

/// The caller-side message, verbatim from the reference app's service layer.
fn insufficient_message(review_count: usize) -> String {
    format!(
        "needs at least {MIN_OPTIMIZATION_REVIEWS} reviews for this preset; found {review_count}"
    )
}

/// The core's `Display` prefixes every optimizer error with `optimizer failed: `.
/// Drop it so both CLIs print the same sentence the Python adapter raises.
fn insufficient_text(error: &fsrs_full_core::FsrsError) -> String {
    let rendered = error.to_string();
    rendered
        .strip_prefix("optimizer failed: ")
        .unwrap_or(&rendered)
        .to_owned()
}

// --------------------------------------------------------------------------- //
// Commands
// --------------------------------------------------------------------------- //

fn load_current_parameters(path: Option<&Path>) -> Result<Vec<f64>, CliError> {
    match path {
        None => Ok(DEFAULT_WEIGHTS.to_vec()),
        Some(path) => {
            let text = fs::read_to_string(path).map_err(|error| {
                CliError::Input(format!("cannot read {}: {error}", path.display()))
            })?;
            let value: serde_json::Value = serde_json::from_str(&text).map_err(|error| {
                CliError::Input(format!("{}: {}", path.display(), serde_message(&error)))
            })?;
            let array = value
                .get("parameters")
                .or_else(|| value.get("weights"))
                .unwrap_or(&value);
            let items = array.as_array().ok_or_else(|| {
                CliError::Input(format!(
                    "{}: expected a JSON array of 21 numbers",
                    path.display()
                ))
            })?;
            items
                .iter()
                .enumerate()
                .map(|(index, item)| {
                    item.as_f64().ok_or_else(|| {
                        CliError::Input(format!(
                            "{}: parameters[{index}] is not a number",
                            path.display()
                        ))
                    })
                })
                .collect()
        }
    }
}

fn optimization_status_for(
    review_count: usize,
    card_count: usize,
    last_review_count: Option<u32>,
    days_since_last: Option<i64>,
) -> OptimizationStatus {
    optimization_status(
        count_as_u32(review_count),
        count_as_u32(card_count),
        last_review_count,
        days_since_last,
    )
}

#[allow(clippy::too_many_arguments)]
fn optimize(
    logs: &Path,
    preset: Option<&str>,
    current_params: Option<&Path>,
    output: Option<&str>,
    format: Format,
    last_review_count: Option<u32>,
    days_since_last: Option<i64>,
) -> Result<u8, CliError> {
    let reviews = read_reviews(logs)?;
    let current_parameters = load_current_parameters(current_params)?;
    let (sequences, card_count) = sequences(&reviews);
    let review_count = reviews.len();

    if review_count < MIN_OPTIMIZATION_REVIEWS as usize {
        return Err(CliError::Insufficient(insufficient_message(review_count)));
    }

    let started = Instant::now();
    let fitted = optimize_parameters(&sequences, true, None)
        .map_err(|error| CliError::Insufficient(insufficient_text(&error)))?;
    let duration_ms = started.elapsed().as_millis().min(u128::from(u64::MAX)) as u64;
    let parameters: Vec<f64> = fitted.iter().map(|&value| f64::from(value)).collect();
    let status =
        optimization_status_for(review_count, card_count, last_review_count, days_since_last);

    let text = match format {
        Format::Json => {
            let payload = serde_json::json!({
                "preset": preset,
                "parameters": parameters,
                "previous_parameters": current_parameters,
                "review_count": status.review_count,
                "card_count": status.card_count,
                "duration_ms": duration_ms,
                "status": status_value(&status),
            });
            serde_json::to_string_pretty(&payload).map_err(|error| {
                CliError::Input(format!("cannot render the result as JSON: {error}"))
            })?
        }
        Format::Text => {
            let mut lines = vec![
                format!("preset: {}", preset.unwrap_or("(none)")),
                format!("review_count: {}", status.review_count),
                format!("card_count: {}", status.card_count),
                format!("duration_ms: {duration_ms}"),
                "parameters:".to_owned(),
            ];
            lines.extend(parameter_lines(&parameters));
            lines.push("status:".to_owned());
            lines.extend(status_lines(&status, "  "));
            lines.push("previous_parameters:".to_owned());
            lines.extend(parameter_lines(&current_parameters));
            lines.join("\n")
        }
    };

    emit(&text, output)?;
    Ok(EXIT_OK)
}

fn status(
    logs: &Path,
    preset: Option<&str>,
    output: Option<&str>,
    format: Format,
    last_review_count: Option<u32>,
    days_since_last: Option<i64>,
) -> Result<u8, CliError> {
    let reviews = read_reviews(logs)?;
    let (_, card_count) = sequences(&reviews);
    let status = optimization_status_for(
        reviews.len(),
        card_count,
        last_review_count,
        days_since_last,
    );

    let skip_reason = if status.can_optimize {
        None
    } else {
        Some(insufficient_message(reviews.len()))
    };

    let text = match format {
        Format::Json => {
            let mut payload = status_value(&status);
            let object = payload.as_object_mut().ok_or_else(|| {
                CliError::Input("cannot render the status as a JSON object".to_owned())
            })?;
            object.insert("preset".to_owned(), serde_json::json!(preset));
            object.insert("skip_reason".to_owned(), serde_json::json!(skip_reason));
            serde_json::to_string_pretty(&payload).map_err(|error| {
                CliError::Input(format!("cannot render the result as JSON: {error}"))
            })?
        }
        Format::Text => {
            let mut lines = vec![format!("preset: {}", preset.unwrap_or("(none)"))];
            lines.extend(status_lines(&status, ""));
            if let Some(reason) = skip_reason {
                lines.push(format!("skip_reason: {reason}"));
            }
            lines.join("\n")
        }
    };

    emit(&text, output)?;
    // A short history is a state, not an error: `optimize` is where it becomes
    // exit code 1.
    Ok(EXIT_OK)
}
