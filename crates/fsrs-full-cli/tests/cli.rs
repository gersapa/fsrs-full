//! Integration tests for the batch binary.
//!
//! The headline test is [`optimize_matches_the_python_cli_fixture`]: the
//! parameters this binary computes for `tests/integration/fixtures/reviews_5000.jsonl`
//! must equal, bit for bit, the vector the Python `fsrs-full` CLI produced for the
//! same file. That is the phase's definition of done -- two front ends, one core.
//!
//! `assert_cmd` is used for the assertions; the binary path comes from Cargo's
//! `CARGO_BIN_EXE_*` variable rather than `Command::cargo_bin`, which is
//! deprecated in current `assert_cmd` releases.

use std::fs;
use std::path::PathBuf;

use assert_cmd::Command;
use serde_json::Value;

fn fixtures() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("tests")
        .join("integration")
        .join("fixtures")
}

fn reviews() -> PathBuf {
    fixtures().join("reviews_5000.jsonl")
}

fn expected_parameters() -> Vec<f64> {
    let text = fs::read_to_string(fixtures().join("reviews_5000_parameters.json"))
        .expect("the Python CLI fixture is committed");
    serde_json::from_str(&text).expect("the fixture is a JSON array of numbers")
}

fn cli() -> Command {
    Command::new(env!("CARGO_BIN_EXE_fsrs-full-cli"))
}

/// A scratch path under the system temp directory, unique to this process.
fn scratch(name: &str) -> PathBuf {
    std::env::temp_dir().join(format!("fsrs-full-cli-{}-{name}", std::process::id()))
}

fn write_rows(count: usize) -> PathBuf {
    let text = fs::read_to_string(reviews()).expect("the fixture is committed");
    let rows: Vec<&str> = text.lines().take(count).collect();
    let path = scratch(&format!("rows-{count}.jsonl"));
    fs::write(&path, format!("{}\n", rows.join("\n"))).expect("temp file is writable");
    path
}

fn optimize_json(path: &PathBuf) -> Value {
    let output = cli()
        .args(["optimize", "--logs"])
        .arg(path)
        .args(["--format", "json"])
        .output()
        .expect("the binary runs");
    assert!(
        output.status.success(),
        "optimize failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    serde_json::from_slice(&output.stdout).expect("optimize --format json emits JSON")
}

#[test]
fn version_prints_the_crate_version() {
    let output = cli().arg("--version").output().expect("the binary runs");
    assert!(output.status.success());
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(
        stdout.contains(env!("CARGO_PKG_VERSION")),
        "unexpected stdout: {stdout}"
    );
}

#[test]
fn optimize_matches_the_python_cli_fixture() {
    let payload = optimize_json(&reviews());

    let parameters: Vec<f64> = payload["parameters"]
        .as_array()
        .expect("parameters is an array")
        .iter()
        .map(|value| value.as_f64().expect("a parameter is a number"))
        .collect();

    assert_eq!(parameters.len(), 21);
    assert_eq!(
        parameters,
        expected_parameters(),
        "the Rust CLI and the Python CLI must fit the same vector"
    );
    assert_eq!(payload["review_count"], 5_000);
    assert_eq!(payload["card_count"], 200);
    assert!(payload["duration_ms"].as_u64().is_some());
}

#[test]
fn optimize_is_deterministic() {
    let first = optimize_json(&reviews());
    let second = optimize_json(&reviews());
    assert_eq!(first["parameters"], second["parameters"]);
}

#[test]
fn optimize_with_too_few_reviews_exits_with_code_1() {
    let path = write_rows(399);

    let output = cli()
        .args(["optimize", "--logs"])
        .arg(&path)
        .output()
        .expect("the binary runs");

    assert_eq!(output.status.code(), Some(1));
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("needs at least 400 reviews for this preset; found 399"),
        "unexpected stderr: {stderr}"
    );
}

#[test]
fn a_history_without_a_positive_gap_exits_with_code_1() {
    let row = "{\"card_id\":0,\"rating\":3,\"review_time\":\"2026-01-01T09:00:00Z\",\"elapsed_study_days\":0}";
    let path = scratch("same-day.jsonl");
    fs::write(&path, format!("{}\n", vec![row; 400].join("\n"))).expect("temp file is writable");

    let output = cli()
        .args(["optimize", "--logs"])
        .arg(&path)
        .output()
        .expect("the binary runs");

    assert_eq!(output.status.code(), Some(1));
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("no reviews span more than one study day"),
        "unexpected stderr: {stderr}"
    );
}

#[test]
fn a_utf8_byte_order_mark_is_tolerated() {
    let text = fs::read_to_string(reviews()).expect("the fixture is committed");
    let rows: Vec<&str> = text.lines().take(400).collect();
    let path = scratch("bom.jsonl");
    fs::write(&path, format!("\u{feff}{}\n", rows.join("\n"))).expect("temp file is writable");

    cli()
        .args(["optimize", "--logs"])
        .arg(&path)
        .assert()
        .success();
}

#[test]
fn an_invalid_row_names_the_line_and_exits_with_code_2() {
    let path = scratch("invalid.jsonl");
    fs::write(
        &path,
        concat!(
            "{\"card_id\":0,\"rating\":3,\"review_time\":\"2026-01-01T09:00:00Z\",",
            "\"elapsed_study_days\":0}\n",
            "{\"card_id\":0,\"review_time\":\"2026-01-02T09:00:00Z\",",
            "\"elapsed_study_days\":1}\n",
        ),
    )
    .expect("temp file is writable");

    let output = cli()
        .args(["optimize", "--logs"])
        .arg(&path)
        .output()
        .expect("the binary runs");

    assert_eq!(output.status.code(), Some(2));
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("line 2") && stderr.contains("rating"),
        "unexpected stderr: {stderr}"
    );
}

#[test]
fn status_reports_the_policy_block() {
    let output = cli()
        .args(["status", "--logs"])
        .arg(reviews())
        .args(["--format", "json"])
        .output()
        .expect("the binary runs");
    assert!(output.status.success());

    let payload: Value = serde_json::from_slice(&output.stdout).expect("status emits JSON");
    assert_eq!(payload["review_count"], 5_000);
    assert_eq!(payload["card_count"], 200);
    assert_eq!(payload["can_optimize"], true);
    assert_eq!(payload["recommended"], true);
    assert_eq!(payload["is_due"], true);
    assert_eq!(payload["reviews_since_last"], 5_000);
    assert_eq!(payload["next_due_at_review_count"], 400);
    assert_eq!(payload["skip_reason"], Value::Null);
}

#[test]
fn status_below_the_floor_still_exits_0_and_explains_why() {
    let path = write_rows(399);

    let output = cli()
        .args(["status", "--logs"])
        .arg(&path)
        .output()
        .expect("the binary runs");

    assert_eq!(output.status.code(), Some(0));
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(stdout.contains("can_optimize: false"), "{stdout}");
    assert!(
        stdout.contains("skip_reason: needs at least 400 reviews for this preset; found 399"),
        "{stdout}"
    );
}

#[test]
fn output_flag_writes_the_same_bytes_it_would_print() {
    let path = scratch("optimize.json");
    let _ = fs::remove_file(&path);

    cli()
        .args(["optimize", "--logs"])
        .arg(reviews())
        .args(["--format", "json", "--output"])
        .arg(&path)
        .assert()
        .success()
        .stdout("");

    let written: Value =
        serde_json::from_str(&fs::read_to_string(&path).expect("the file was written"))
            .expect("the file is JSON");
    let printed = optimize_json(&reviews());
    assert_eq!(written["parameters"], printed["parameters"]);
    fs::remove_file(&path).expect("the temp file is removable");
}

#[test]
fn text_output_lists_all_21_weights() {
    let output = cli()
        .args(["optimize", "--logs"])
        .arg(reviews())
        .output()
        .expect("the binary runs");
    assert!(output.status.success());

    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(stdout.contains("parameters:"), "{stdout}");
    assert!(stdout.contains("status:"), "{stdout}");
    for index in 0..21 {
        assert!(stdout.contains(&format!("w[{index}] = ")), "{stdout}");
    }
}
