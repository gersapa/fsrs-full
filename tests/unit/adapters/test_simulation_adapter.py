from __future__ import annotations

import json

import pytest

from fsrs_core.adapters.fsrs import simulation as adapter
from fsrs_core.adapters.fsrs.simulation import (
    RustSimulationEngine,
    _card_dict,
    _config_dict,
    _revlogs_from_logs,
    _series_from_payload,
)
from fsrs_core.domain.simulation import (
    SimulatedCard,
    SimulationLimits,
    SimulationProfile,
    SimulationRequest,
)
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS
from fsrs_core.kernel.errors import SimulationError


def _request() -> SimulationRequest:
    return SimulationRequest(
        parameters=DEFAULT_FSRS6_PARAMETERS,
        desired_retention=0.9,
        profile=SimulationProfile(),
        limits=SimulationLimits(deck_size=1, learn_span_days=1),
        seed=42,
    )


def _payload() -> dict[str, object]:
    return {
        "memorized_per_day": [1.5],
        "review_per_day": [2],
        "learn_per_day": [1],
        "new_introduced_per_day": [1],
        "introduced_per_day": [3],
        "cost_per_day": [12.5],
        "correct_per_day": [2],
        "average_desired_retention": 0.9,
        "cards": [
            {
                "stability": 10.0,
                "difficulty": 5.0,
                "last_date": 0.0,
                "due": 2.0,
                "interval": 2.0,
                "lapses": 0,
                "desired_retention": 0.9,
            }
        ],
    }


def test_config_dict_contains_every_native_key() -> None:
    config = _config_dict(SimulationProfile(), SimulationLimits(deck_size=10))

    assert set(config) == {
        "deck_size",
        "learn_span_days",
        "max_cost_per_day_seconds",
        "maximum_interval_days",
        "learn_limit_per_day",
        "review_limit_per_day",
        "new_cards_ignore_review_limit",
        "suspend_after_lapses",
        "first_rating_prob",
        "review_rating_prob",
        "learning_step_transitions",
        "relearning_step_transitions",
        "state_rating_costs",
        "learning_step_count",
        "relearning_step_count",
    }


def test_card_dict_round_trips() -> None:
    card = SimulatedCard(
        stability=10.0,
        difficulty=5.0,
        last_date=-3.0,
        due=1.0,
        interval=4.0,
        lapses=2,
        desired_retention=0.85,
    )

    assert _card_dict(card) == {
        "stability": 10.0,
        "difficulty": 5.0,
        "last_date": -3.0,
        "due": 1.0,
        "interval": 4.0,
        "lapses": 2,
        "desired_retention": 0.85,
    }


def test_series_payload_maps_every_field() -> None:
    series = _series_from_payload(_payload())

    assert len(series.days) == 1
    day = series.days[0]
    assert day.new_introduced == 1
    assert day.introduced_total == 3
    assert day.reviews == 2
    assert day.learn == 1
    assert day.seconds == 12.5
    assert day.correct == 2
    assert series.average_desired_retention == 0.9
    assert series.final_cards[0].stability == 10.0


def test_series_payload_rejects_mismatched_lengths() -> None:
    payload = _payload()
    payload["review_per_day"] = [1, 2]

    with pytest.raises(SimulationError, match="different lengths"):
        _series_from_payload(payload)


def test_revlogs_use_stable_small_card_ids(tmp_path) -> None:
    from fsrs_core.cli.main import load_review_logs

    path = tmp_path / "logs.jsonl"
    rows = [
        {"card_id": 7, "rating": 3, "review_time": "2026-01-01T09:00:00Z", "elapsed_study_days": 1},
        {"card_id": 7, "rating": 1, "review_time": "2026-01-02T09:00:00Z", "elapsed_study_days": 1},
        {"card_id": 9, "rating": 4, "review_time": "2026-01-03T09:00:00Z", "elapsed_study_days": 2},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")

    mapped = _revlogs_from_logs(load_review_logs(path))

    assert [row["card_id"] for row in mapped] == [1, 1, 2]
    assert [row["review_kind"] for row in mapped] == [1, 1, 1]
    assert mapped[0]["button_chosen"] == 3


def test_engine_maps_value_error(monkeypatch) -> None:
    class Broken:
        @staticmethod
        def simulate(*args, **kwargs):
            raise ValueError("bad simulation input")

    monkeypatch.setattr(adapter, "_native", Broken())

    with pytest.raises(SimulationError, match="bad simulation input"):
        RustSimulationEngine().simulate(_request())


def test_engine_maps_missing_native_function(monkeypatch) -> None:
    class Stale:
        pass

    monkeypatch.setattr(adapter, "_native", Stale())

    with pytest.raises(SimulationError, match="rebuild"):
        RustSimulationEngine().simulate(_request())


def test_engine_round_trips_native_payload(monkeypatch) -> None:
    class Fake:
        @staticmethod
        def simulate(*args, **kwargs):
            return _payload()

    monkeypatch.setattr(adapter, "_native", Fake())

    series = RustSimulationEngine().simulate(_request())

    assert series.method == "upstream"
    assert series.days[0].reviews == 2
    assert series.final_cards[0].due == 2.0
