"""End-to-end tests for the ``fsrs-full`` command line (A9).

The CLI is exercised in-process -- ``main([...])`` -- so a failure points at the
command rather than at a subprocess wrapper. The cross-binary half of the phase's
definition of done lives in ``crates/fsrs-full-cli/tests/cli.rs``, which compares
the Rust binary against ``fixtures/reviews_5000_parameters.json``; the last test
here keeps that fixture honest by re-deriving it from this CLI.
"""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from fsrs_core.cli.main import main

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BIG_FIXTURE = FIXTURES / "reviews_5000.jsonl"
BIG_PARAMETERS = FIXTURES / "reviews_5000_parameters.json"

START = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)

#: One card's review sequence from the reference adapter's test corpus.
PATTERN = ((3, 0), (3, 1), (3, 3), (2, 7), (3, 15), (4, 30))


def _rows(log_count: int, card_count: int = 40) -> list[dict[str, object]]:
    """``log_count`` deterministic reviews spread over ``card_count`` cards."""
    rows: list[dict[str, object]] = []
    for index in range(log_count):
        card = index % card_count
        rating, gap = PATTERN[(index // card_count) % len(PATTERN)]
        rows.append(
            {
                "card_id": card,
                "rating": rating,
                "review_time": (START + timedelta(days=index)).isoformat(),
                "elapsed_study_days": gap,
                "duration_ms": 1_000,
            }
        )
    return rows


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> Path:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")))
            handle.write("\n")
    return path


def test_optimize_reports_parameters_counts_and_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logs = _write_jsonl(tmp_path / "reviews.jsonl", _rows(1_000))

    code = main(["optimize", "--logs", str(logs), "--format", "json"])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["parameters"]) == 21
    assert all(isinstance(value, float) for value in payload["parameters"])
    assert payload["review_count"] == 1_000
    assert payload["card_count"] == 40
    assert len(payload["previous_parameters"]) == 21
    assert set(payload["status"]) == {
        "review_count",
        "card_count",
        "can_optimize",
        "recommended",
        "is_due",
        "reviews_since_last",
        "next_due_at_review_count",
    }
    assert payload["status"]["can_optimize"] is True
    assert payload["status"]["recommended"] is True


def test_optimize_text_output_lists_every_weight(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logs = _write_jsonl(tmp_path / "reviews.jsonl", _rows(1_000))

    assert main(["optimize", "--logs", str(logs)]) == 0

    out = capsys.readouterr().out
    assert "parameters:" in out
    assert "status:" in out
    for index in range(21):
        assert f"w[{index}] = " in out


def test_optimize_writes_to_a_file(tmp_path: Path) -> None:
    logs = _write_jsonl(tmp_path / "reviews.jsonl", _rows(1_000))
    output = tmp_path / "result.json"

    assert main(["optimize", "--logs", str(logs), "--format", "json", "--output", str(output)]) == 0

    payload = json.loads(output.read_text(encoding="utf-8"))
    assert len(payload["parameters"]) == 21


def test_optimize_below_the_floor_exits_1_with_the_caller_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logs = _write_jsonl(tmp_path / "reviews.jsonl", _rows(399))

    assert main(["optimize", "--logs", str(logs)]) == 1

    err = capsys.readouterr().err
    assert "needs at least 400 reviews for this preset; found 399" in err


def test_a_row_missing_a_field_exits_2_and_names_the_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good = {
        "card_id": 0,
        "rating": 3,
        "review_time": START.isoformat(),
        "elapsed_study_days": 0,
    }
    broken = {key: value for key, value in good.items() if key != "rating"}
    logs = _write_jsonl(tmp_path / "reviews.jsonl", [good, broken])

    assert main(["optimize", "--logs", str(logs)]) == 2

    err = capsys.readouterr().err
    assert "line 2" in err
    assert "rating" in err


def test_a_row_with_an_out_of_range_rating_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = _rows(10)
    rows[3]["rating"] = 5
    logs = _write_jsonl(tmp_path / "reviews.jsonl", rows)

    assert main(["optimize", "--logs", str(logs)]) == 2
    assert "between 1 and 4" in capsys.readouterr().err


def test_an_unsupported_extension_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "reviews.txt"
    path.write_text("not a review export", encoding="utf-8")

    assert main(["optimize", "--logs", str(path)]) == 2
    assert "unsupported extension" in capsys.readouterr().err


def test_csv_and_jsonl_produce_the_same_parameters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = _rows(1_000)
    jsonl = _write_jsonl(tmp_path / "reviews.jsonl", rows)
    csv_path = tmp_path / "reviews.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "card_id",
                "rating",
                "review_time",
                "elapsed_study_days",
                "duration_ms",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)

    assert main(["optimize", "--logs", str(jsonl), "--format", "json"]) == 0
    from_jsonl = json.loads(capsys.readouterr().out)["parameters"]

    assert main(["optimize", "--logs", str(csv_path), "--format", "json"]) == 0
    from_csv = json.loads(capsys.readouterr().out)["parameters"]

    assert from_csv == from_jsonl


def test_status_reports_the_policy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logs = _write_jsonl(tmp_path / "reviews.jsonl", _rows(1_000))

    assert main(["status", "--logs", str(logs), "--format", "json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["review_count"] == 1_000
    assert payload["card_count"] == 40
    assert payload["can_optimize"] is True
    assert payload["recommended"] is True
    assert payload["is_due"] is True
    assert payload["reviews_since_last"] == 1_000
    assert payload["next_due_at_review_count"] == 400
    assert payload["skip_reason"] is None


def test_status_with_a_prior_run_applies_the_due_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logs = _write_jsonl(tmp_path / "reviews.jsonl", _rows(1_000))

    assert (
        main(
            [
                "status",
                "--logs",
                str(logs),
                "--last-review-count",
                "400",
                "--days-since-last",
                "30",
                "--format",
                "json",
            ]
        )
        == 0
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload["is_due"] is True
    assert payload["reviews_since_last"] == 600
    assert payload["next_due_at_review_count"] == 800


def test_status_below_the_floor_reports_the_skip_reason_but_exits_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logs = _write_jsonl(tmp_path / "reviews.jsonl", _rows(399))

    assert main(["status", "--logs", str(logs)]) == 0

    out = capsys.readouterr().out
    assert "can_optimize: false" in out
    assert "skip_reason: needs at least 400 reviews for this preset; found 399" in out


def test_schedule_prints_the_four_review_preview(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    card = tmp_path / "card.json"
    card.write_text(
        json.dumps(
            {
                "state": 2,
                "step": None,
                "stability": 10.0,
                "difficulty": 5.0,
                "last_review": "2026-01-01T09:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "parameters": [0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194,
                               0.001, 1.8722, 0.1666, 0.796, 1.4835, 0.0614, 0.2629,
                               1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542],
                "desired_retention": 0.9,
                "learning_steps": ["1m", "10m"],
                "relearning_steps": ["10m"],
                "maximum_interval": 36500,
            }
        ),
        encoding="utf-8",
    )

    code = main(
        [
            "schedule",
            "--card",
            str(card),
            "--rating",
            "3",
            "--elapsed-days",
            "10",
            "--config",
            str(config),
        ]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "selected_rating: GOOD" in out
    assert "elapsed_engine_days: 10" in out
    assert "retrievability: " in out
    for rating in ("AGAIN", "HARD", "GOOD", "EASY"):
        assert rating in out


def test_a_config_with_an_invalid_retention_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"state": 0}), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"desired_retention": 1.5}), encoding="utf-8")

    code = main(
        [
            "schedule",
            "--card",
            str(card),
            "--rating",
            "3",
            "--elapsed-days",
            "0",
            "--config",
            str(config),
        ]
    )

    assert code == 2
    assert "desired_retention" in capsys.readouterr().err


def test_current_params_with_the_wrong_length_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logs = _write_jsonl(tmp_path / "reviews.jsonl", _rows(1_000))
    params = tmp_path / "params.json"
    params.write_text(json.dumps([0.5] * 20), encoding="utf-8")

    assert main(["optimize", "--logs", str(logs), "--current-params", str(params)]) == 2
    assert "expected 21 parameters, got 20" in capsys.readouterr().err


def test_selfcheck_passes_without_py_fsrs(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["selfcheck"]) == 0
    assert "selfcheck: 11/11 cases match py-fsrs 6.3.2" in capsys.readouterr().out


def test_a_missing_native_module_exits_3(tmp_path: Path) -> None:
    """Exit code 3 is the entry point's job, not each command's."""
    import subprocess
    import sys

    script = (
        "import sys\n"
        "sys.modules['fsrs_core._native'] = None\n"
        "from fsrs_core.cli.main import main\n"
        "raise SystemExit(main(['selfcheck']))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )

    assert completed.returncode == 3, completed.stderr
    assert "native extension" in completed.stderr


def test_compare_without_its_dev_dependencies_exits_3(tmp_path: Path) -> None:
    import subprocess
    import sys

    log = tmp_path / "reviews.jsonl"
    _write_jsonl(
        log,
        [
            {
                "card_id": 0,
                "rating": 3,
                "review_time": START.isoformat(),
                "elapsed_study_days": 1,
            }
        ],
    )
    script = (
        "import sys\n"
        "sys.modules['fsrs_rs_python'] = None\n"
        "from fsrs_core.cli.main import main\n"
        f"raise SystemExit(main(['compare', '--logs', {str(log)!r}, '--against-reference']))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )

    assert completed.returncode == 3, completed.stderr
    assert "dev dependencies" in completed.stderr


def test_importing_the_cli_does_not_import_py_fsrs() -> None:
    """``compare`` is the only command that may reach py-fsrs, and lazily."""
    import subprocess
    import sys

    script = (
        "import sys\n"
        "import fsrs_core.cli.main\n"
        "import fsrs_core.cli.selfcheck\n"
        "print('fsrs' in sys.modules)\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "False"


def test_the_committed_fixture_matches_this_cli(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The Rust test compares against this file; it must not go stale."""
    assert main(["optimize", "--logs", str(BIG_FIXTURE), "--format", "json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    expected = json.loads(BIG_PARAMETERS.read_text(encoding="utf-8"))
    assert payload["parameters"] == expected
    assert payload["review_count"] == 5_000
    assert payload["card_count"] == 200
