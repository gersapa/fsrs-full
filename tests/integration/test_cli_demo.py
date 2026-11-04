from __future__ import annotations

import json

from fsrs_core.cli.demo import main

BASE = ["--now", "2026-10-30T09:00:00Z", "--timezone", "Europe/Berlin", "--no-fuzz"]


def test_queue_json(capsys: object) -> None:
    code = main([*BASE, "--json", "queue"])
    assert code == 0
    output = capsys.readouterr().out  # type: ignore[attr-defined]
    data = json.loads(output)
    assert len(data["items"]) == 5
    assert all(item["bucket"] == "new" for item in data["items"])


def test_preview_json(capsys: object) -> None:
    code = main([*BASE, "--json", "preview"])
    assert code == 0
    output = capsys.readouterr().out  # type: ignore[attr-defined]
    data = json.loads(output)
    assert data["effective_desired_retention"] == 0.9
    assert set(data["outcomes"]) == {"1", "2", "3", "4"}


def test_review_json(capsys: object) -> None:
    code = main([*BASE, "--json", "review", "--rating", "good"])
    assert code == 0
    output = capsys.readouterr().out  # type: ignore[attr-defined]
    data = json.loads(output)
    assert data["log"]["state_before"] == 0
    assert data["card"]["reps"] == 1


def test_stats_json(capsys: object) -> None:
    code = main([*BASE, "--json", "stats", "--days", "7"])
    assert code == 0
    output = capsys.readouterr().out  # type: ignore[attr-defined]
    data = json.loads(output)
    assert data["retention"]["counts"]["total"] == 0
    assert data["lapses"]["reviews"] == 0
