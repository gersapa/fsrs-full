"""Rust-backed implementation of the aggregate simulation port."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from fsrs_core import _native
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.simulation import (
    SimulatedCard,
    SimulationDay,
    SimulationLimits,
    SimulationProfile,
    SimulationRequest,
    SimulationSeries,
)
from fsrs_core.kernel.enums import State
from fsrs_core.kernel.errors import SimulationError
from fsrs_core.kernel.ids import CardId

_REVIEW_KIND: dict[State, int] = {
    State.NEW: 0,
    State.LEARNING: 0,
    State.REVIEW: 1,
    State.RELEARNING: 2,
}


def _config_dict(
    profile: SimulationProfile, limits: SimulationLimits
) -> dict[str, object]:
    return {
        "deck_size": limits.deck_size,
        "learn_span_days": limits.learn_span_days,
        "max_cost_per_day_seconds": limits.max_cost_per_day_seconds,
        "maximum_interval_days": limits.maximum_interval_days,
        "learn_limit_per_day": limits.learn_limit_per_day,
        "review_limit_per_day": limits.review_limit_per_day,
        "new_cards_ignore_review_limit": limits.new_cards_ignore_review_limit,
        "suspend_after_lapses": limits.suspend_after_lapses,
        "first_rating_prob": list(profile.first_rating_prob),
        "review_rating_prob": list(profile.review_rating_prob),
        "learning_step_transitions": [
            list(row) for row in profile.learning_step_transitions
        ],
        "relearning_step_transitions": [
            list(row) for row in profile.relearning_step_transitions
        ],
        "state_rating_costs": [list(row) for row in profile.state_rating_costs],
        "learning_step_count": profile.learning_step_count,
        "relearning_step_count": profile.relearning_step_count,
    }


def _card_dict(card: SimulatedCard) -> dict[str, object]:
    return {
        "stability": card.stability,
        "difficulty": card.difficulty,
        "last_date": card.last_date,
        "due": card.due,
        "interval": card.interval,
        "lapses": card.lapses,
        "desired_retention": card.desired_retention,
    }


def _as_float(value: object, *, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SimulationError(f"simulation payload field {field!r} is not a number")
    return float(value)


def _as_int(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SimulationError(f"simulation payload field {field!r} is not an integer")
    return value


def _floats(payload: Mapping[str, object], key: str) -> tuple[float, ...]:
    value = payload.get(key)
    if not isinstance(value, list):
        raise SimulationError(f"simulation payload is missing {key!r}")
    return tuple(float(item) for item in value)


def _ints(payload: Mapping[str, object], key: str) -> tuple[int, ...]:
    value = payload.get(key)
    if not isinstance(value, list):
        raise SimulationError(f"simulation payload is missing {key!r}")
    return tuple(int(item) for item in value)


def _cards(payload: Mapping[str, object]) -> tuple[SimulatedCard, ...]:
    value = payload.get("cards")
    if not isinstance(value, list):
        raise SimulationError("simulation payload is missing 'cards'")
    cards: list[SimulatedCard] = []
    for item in value:
        if not isinstance(item, dict):
            raise SimulationError("simulation payload contains a non-object card")
        cards.append(
            SimulatedCard(
                stability=float(item["stability"]),
                difficulty=float(item["difficulty"]),
                last_date=float(item["last_date"]),
                due=float(item["due"]),
                interval=float(item["interval"]),
                lapses=int(item["lapses"]),
                desired_retention=float(item["desired_retention"]),
            )
        )
    return tuple(cards)


def _series_from_payload(payload: Mapping[str, object]) -> SimulationSeries:
    memorized = _floats(payload, "memorized_per_day")
    reviews = _ints(payload, "review_per_day")
    learn = _ints(payload, "learn_per_day")
    new_introduced = _ints(payload, "new_introduced_per_day")
    introduced = _ints(payload, "introduced_per_day")
    costs = _floats(payload, "cost_per_day")
    correct = _ints(payload, "correct_per_day")
    lengths = {
        len(memorized),
        len(reviews),
        len(learn),
        len(new_introduced),
        len(introduced),
        len(costs),
        len(correct),
    }
    if len(lengths) != 1:
        raise SimulationError("simulation payload series have different lengths")
    days = tuple(
        SimulationDay(
            day=index,
            memorized=memorized[index],
            reviews=reviews[index],
            learn=learn[index],
            new_introduced=new_introduced[index],
            introduced_total=introduced[index],
            seconds=costs[index],
            correct=correct[index],
        )
        for index in range(len(memorized))
    )
    average = payload.get("average_desired_retention")
    return SimulationSeries(
        days=days,
        average_desired_retention=(
            None
            if average is None
            else _as_float(average, field="average_desired_retention")
        ),
        final_cards=_cards(payload),
        method="upstream",
    )


def _profile_from_payload(payload: Mapping[str, object]) -> SimulationProfile:
    def matrix(key: str) -> tuple[tuple[float, ...], ...]:
        value = payload.get(key)
        if not isinstance(value, list):
            raise SimulationError(f"profile payload is missing {key!r}")
        return tuple(tuple(float(item) for item in row) for row in value)

    return SimulationProfile(
        first_rating_prob=_floats(payload, "first_rating_prob"),
        review_rating_prob=_floats(payload, "review_rating_prob"),
        learning_step_transitions=matrix("learning_step_transitions"),
        relearning_step_transitions=matrix("relearning_step_transitions"),
        state_rating_costs=matrix("state_rating_costs"),
        learning_step_count=_as_int(
            payload.get("learning_step_count"), field="learning_step_count"
        ),
        relearning_step_count=_as_int(
            payload.get("relearning_step_count"), field="relearning_step_count"
        ),
    )


def _revlogs_from_logs(logs: Sequence[ReviewLog]) -> list[dict[str, object]]:
    card_ids: dict[CardId, int] = {}
    rows: list[dict[str, object]] = []
    for log in logs:
        card_id = card_ids.setdefault(log.card_id, len(card_ids) + 1)
        rows.append(
            {
                "id_ms": int(log.review_time.timestamp() * 1000),
                "card_id": card_id,
                "button_chosen": int(log.rating),
                "review_kind": _REVIEW_KIND[log.state_before],
                "taken_millis": log.duration_ms or 0,
            }
        )
    return rows


class RustSimulationEngine:
    """Aggregate FSRS-6 simulation backed by ``fsrs_core._native``."""

    def simulate(self, request: SimulationRequest) -> SimulationSeries:
        cards = [_card_dict(card) for card in request.existing_cards]
        try:
            payload = _native.simulate(
                _config_dict(request.profile, request.limits),
                list(request.parameters),
                request.desired_retention,
                request.seed,
                cards or None,
            )
        except AttributeError as exc:
            raise SimulationError(
                "the native extension does not include simulation; "
                "rebuild it with `uv run maturin develop`"
            ) from exc
        except ValueError as exc:
            raise SimulationError(str(exc)) from exc
        return _series_from_payload(payload)

    def expected_workload_seconds(self, request: SimulationRequest) -> float:
        cards = [_card_dict(card) for card in request.existing_cards]
        try:
            return float(
                _native.expected_workload(
                    _config_dict(request.profile, request.limits),
                    list(request.parameters),
                    request.desired_retention,
                    cards or None,
                )
            )
        except AttributeError as exc:
            raise SimulationError(
                "the native extension does not include simulation; "
                "rebuild it with `uv run maturin develop`"
            ) from exc
        except ValueError as exc:
            raise SimulationError(str(exc)) from exc

    def optimal_retention(self, request: SimulationRequest) -> float:
        cards = [_card_dict(card) for card in request.existing_cards]
        try:
            return float(
                _native.optimal_retention(
                    _config_dict(request.profile, request.limits),
                    list(request.parameters),
                    cards or None,
                )
            )
        except AttributeError as exc:
            raise SimulationError(
                "the native extension does not include simulation; "
                "rebuild it with `uv run maturin develop`"
            ) from exc
        except ValueError as exc:
            raise SimulationError(str(exc)) from exc

    def extract_profile(
        self,
        logs: Sequence[ReviewLog],
        *,
        day_cutoff: datetime,
        smooth: bool = True,
    ) -> SimulationProfile:
        try:
            payload = _native.extract_simulator_config(
                _revlogs_from_logs(logs),
                int(day_cutoff.timestamp()),
                smooth,
            )
        except AttributeError as exc:
            raise SimulationError(
                "the native extension does not include simulation; "
                "rebuild it with `uv run maturin develop`"
            ) from exc
        except ValueError as exc:
            raise SimulationError(str(exc)) from exc
        return _profile_from_payload(payload)
