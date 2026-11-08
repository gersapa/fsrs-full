from __future__ import annotations

import json
from pathlib import Path

import pytest

from fsrs_core import _native
from fsrs_core.cli.main import main

_NOW = "2026-10-30T09:00:00Z"
_PRESET = "00000000-0000-0000-0000-000000001000"


def _deck() -> dict[str, object]:
    return {
        "schema_version": 1,
        "now": _NOW,
        "settings": {"timezone": "Europe/Berlin", "day_start_hour": 4},
        "presets": [
            {
                "id": _PRESET,
                "name": "Default",
                "desired_retention": 0.9,
                "learning_steps": ["1m", "10m"],
                "relearning_steps": ["10m"],
                "maximum_interval": 36500,
                "enable_fuzzing": False,
                "new_per_day": 2,
                "reviews_per_day": 200,
            }
        ],
        "cards": [
            {
                "id": f"00000000-0000-0000-0000-00000000000{index}",
                "state": "new",
                "preset_id": _PRESET,
                "created_at": "2026-10-29T09:00:00Z",
                "due": "2026-10-30T09:00:00Z",
            }
            for index in range(1, 4)
        ]
        + [
            {
                "id": "00000000-0000-0000-0000-000000000101",
                "state": "review",
                "preset_id": _PRESET,
                "stability": 10.0,
                "difficulty": 5.0,
                "due": "2026-10-30T09:00:00Z",
                "last_review": "2026-10-20T09:00:00Z",
                "created_at": "2026-09-01T09:00:00Z",
                "reps": 5,
                "lapses": 0,
            },
            {
                "id": "00000000-0000-0000-0000-000000000102",
                "state": "review",
                "preset_id": _PRESET,
                "stability": 10.0,
                "difficulty": 5.0,
                "due": "2026-10-28T09:00:00Z",
                "last_review": "2026-10-18T09:00:00Z",
                "created_at": "2026-09-01T09:00:00Z",
                "reps": 5,
                "lapses": 0,
            },
        ],
    }


def _write(tmp_path: Path, name: str, payload: object) -> str:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def test_forecast_json_is_deterministic(tmp_path, capsys) -> None:
    deck = _write(tmp_path, "deck.json", _deck())
    args = ["forecast", "--deck", deck, "--horizon", "5", "--format", "json"]

    assert main(args) == 0
    first = capsys.readouterr().out
    assert main(args) == 0
    second = capsys.readouterr().out

    payload = json.loads(first)
    assert payload["method"] == "schedule"
    assert payload["horizon_days"] == 5
    assert len(payload["days"]) == 5
    assert payload["summary"]["total_reviews"] > 0
    assert payload["assumptions"]["timezone_aware"] is True
    assert first == second


@pytest.mark.skipif(
    not hasattr(_native, "simulate"),
    reason="native extension is stale; rebuild with `uv run maturin develop`",
)
def test_forecast_upstream_json(tmp_path, capsys) -> None:
    deck = _write(tmp_path, "deck.json", _deck())

    code = main(
        [
            "forecast",
            "--deck",
            deck,
            "--horizon",
            "5",
            "--method",
            "upstream",
            "--ratings",
            "profile",
            "--format",
            "json",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["method"] == "upstream"
    assert payload["assumptions"]["timezone_aware"] is False


@pytest.mark.skipif(
    not hasattr(_native, "simulate"),
    reason="native extension is stale; rebuild with `uv run maturin develop`",
)
def test_forecast_both_methods_json(tmp_path, capsys) -> None:
    deck = _write(tmp_path, "deck.json", _deck())

    code = main(
        [
            "forecast",
            "--deck",
            deck,
            "--horizon",
            "5",
            "--method",
            "both",
            "--ratings",
            "profile",
            "--format",
            "json",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schedule"]["method"] == "schedule"
    assert payload["upstream"]["method"] == "upstream"
    assert "divergence" in payload


def test_compare_retention_json(tmp_path, capsys) -> None:
    deck = _write(tmp_path, "deck.json", _deck())

    code = main(
        [
            "compare-retention",
            "--deck",
            deck,
            "--horizon",
            "5",
            "--retentions",
            "0.8,0.9",
            "--ratings",
            "good",
            "--format",
            "json",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert [point["retention"] for point in payload["points"]] == [0.8, 0.9]
    assert payload["recommended"]["retention"] == 0.9


def test_recommend_retention_exits_one_when_nothing_fits(tmp_path, capsys) -> None:
    deck = _write(tmp_path, "deck.json", _deck())

    code = main(
        [
            "recommend-retention",
            "--deck",
            deck,
            "--horizon",
            "5",
            "--retentions",
            "0.9",
            "--max-reviews-per-day",
            "0",
            "--format",
            "json",
        ]
    )

    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["feasible"] is False


def test_what_if_json(tmp_path, capsys) -> None:
    deck = _write(tmp_path, "deck.json", _deck())
    scenarios = _write(
        tmp_path,
        "scenarios.json",
        {
            "scenarios": [
                {"label": "baseline"},
                {"label": "fewer-new", "new_per_day": 1},
            ]
        },
    )

    code = main(
        [
            "what-if",
            "--deck",
            deck,
            "--scenarios",
            scenarios,
            "--horizon",
            "5",
            "--ratings",
            "good",
            "--format",
            "json",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["baseline"]["label"] == "baseline"
    assert [item["label"] for item in payload["outcomes"]] == [
        "baseline",
        "fewer-new",
    ]


def test_synthetic_history_jsonl_and_deck_round_trip(tmp_path, capsys) -> None:
    deck_path = tmp_path / "synthetic_deck.json"

    code = main(
        [
            "synthetic-history",
            "--cards",
            "20",
            "--horizon",
            "30",
            "--seed",
            "5",
            "--format",
            "jsonl",
            "--cards-output",
            str(deck_path),
        ]
    )

    assert code == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line]
    assert lines
    row = json.loads(lines[0])
    assert set(row) == {
        "card_id",
        "rating",
        "review_time",
        "elapsed_study_days",
        "duration_ms",
    }
    assert deck_path.exists()

    code = main(
        [
            "forecast",
            "--deck",
            str(deck_path),
            "--horizon",
            "5",
            "--format",
            "json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["horizon_days"] == 5


def test_synthetic_history_validation_exits_one(tmp_path, capsys) -> None:
    code = main(
        [
            "synthetic-history",
            "--cards",
            "10",
            "--horizon",
            "20",
            "--seed",
            "5",
            "--format",
            "jsonl",
            "--validate-optimizer",
        ]
    )

    assert code == 1
    assert "cannot train the optimizer" in capsys.readouterr().err


def test_bad_schema_version_exits_two(tmp_path, capsys) -> None:
    payload = _deck()
    payload["schema_version"] = 99
    deck = _write(tmp_path, "deck.json", payload)

    assert main(["forecast", "--deck", deck]) == 2
    assert "schema_version" in capsys.readouterr().err


def test_missing_deck_exits_two(tmp_path, capsys) -> None:
    missing = str(tmp_path / "missing.json")

    assert main(["forecast", "--deck", missing]) == 2
    assert "cannot read" in capsys.readouterr().err
