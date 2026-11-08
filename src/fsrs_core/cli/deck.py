"""Load a versioned deck/preset export into the in-memory adapters.

The forecast commands must be reproducible from a file, not from hidden state.
This module is the only place that knows the export schema; the services only
see the same domain objects the application uses.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from fsrs_core.adapters.memory import MemoryStore, MemoryUnitOfWorkFactory
from fsrs_core.cli._parse import (
    CliInputError,
    parse_datetime,
    parse_float,
    parse_int,
    parse_steps,
    read_json,
)
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import DailyLimits, SchedulerConfig
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.settings import UserSettings
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS
from fsrs_core.kernel.enums import State
from fsrs_core.kernel.ids import CardId, PresetId, UserId

SCHEMA_VERSION = 1
_DEFAULT_NOW = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
_STATE_NAMES: Mapping[str, State] = {
    "new": State.NEW,
    "learning": State.LEARNING,
    "review": State.REVIEW,
    "relearning": State.RELEARNING,
}


@dataclass(frozen=True, slots=True)
class Deck:
    """A loaded export plus the store that serves it."""

    uow_factory: MemoryUnitOfWorkFactory
    user_id: UserId
    settings: UserSettings
    presets: tuple[SchedulingPreset, ...]
    cards: tuple[Card, ...]
    now: datetime


def _uuid(value: object, *, where: str, field: str, default: UUID) -> UUID:
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise CliInputError(f"{where}: field {field!r} must be a UUID string")
    try:
        return UUID(value)
    except ValueError as exc:
        raise CliInputError(
            f"{where}: field {field!r} is not a valid UUID: {value!r}"
        ) from exc


def _optional_float(value: object, *, where: str, field: str) -> float | None:
    if value is None:
        return None
    return parse_float(value, where=where, field=field)


def _optional_int(value: object, *, where: str, field: str) -> int | None:
    if value is None:
        return None
    return parse_int(value, where=where, field=field)


def _state(value: object, *, where: str) -> State:
    if isinstance(value, int) and not isinstance(value, bool):
        try:
            return State(value)
        except ValueError as exc:
            raise CliInputError(f"{where}: invalid card state {value!r}") from exc
    if isinstance(value, str):
        state = _STATE_NAMES.get(value.strip().lower())
        if state is not None:
            return state
    raise CliInputError(f"{where}: invalid card state {value!r}")


def _mapping(value: object, *, where: str, field: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise CliInputError(f"{where}: field {field!r} must be a JSON object")
    return value


def _sequence(value: object, *, where: str, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise CliInputError(f"{where}: field {field!r} must be a JSON array")
    return value


def _parse_preset(
    raw: Mapping[str, Any],
    *,
    where: str,
    user_id: UserId,
    now: datetime,
    index: int,
) -> SchedulingPreset:
    preset_id = PresetId(
        _uuid(raw.get("id"), where=where, field="id", default=UUID(int=1000 + index))
    )
    parameters: tuple[float, ...]
    if raw.get("parameters") is None:
        parameters = DEFAULT_FSRS6_PARAMETERS
    else:
        values = _sequence(raw["parameters"], where=where, field="parameters")
        parameters = tuple(
            parse_float(value, where=where, field=f"parameters[{i}]")
            for i, value in enumerate(values)
        )
    if len(parameters) != 21:
        raise CliInputError(f"{where}: 'parameters' must contain 21 numbers")

    scheduler = SchedulerConfig(
        parameters=parameters,
        desired_retention=parse_float(
            raw.get("desired_retention", 0.9),
            where=where,
            field="desired_retention",
        ),
        learning_steps=parse_steps(
            raw.get("learning_steps", ["1m", "10m"]),
            where=where,
            field="learning_steps",
        ),
        relearning_steps=parse_steps(
            raw.get("relearning_steps", ["10m"]),
            where=where,
            field="relearning_steps",
        ),
        maximum_interval=parse_int(
            raw.get("maximum_interval", 36_500),
            where=where,
            field="maximum_interval",
        ),
        enable_fuzzing=bool(raw.get("enable_fuzzing", False)),
    )
    limits = DailyLimits(
        new_per_day=parse_int(
            raw.get("new_per_day", 20), where=where, field="new_per_day"
        ),
        reviews_per_day=parse_int(
            raw.get("reviews_per_day", 200), where=where, field="reviews_per_day"
        ),
    )
    created = (
        parse_datetime(raw["created_at"], where=where, field="created_at")
        if raw.get("created_at") is not None
        else now
    )
    updated = (
        parse_datetime(raw["updated_at"], where=where, field="updated_at")
        if raw.get("updated_at") is not None
        else now
    )
    return SchedulingPreset(
        id=preset_id,
        user_id=user_id,
        name=str(raw.get("name", f"Preset {index + 1}")),
        scheduler=scheduler,
        limits=limits,
        created_at=created,
        updated_at=updated,
        version=parse_int(raw.get("version", 0), where=where, field="version"),
    )


def _parse_card(
    raw: Mapping[str, Any],
    *,
    where: str,
    user_id: UserId,
    default_preset: PresetId,
    now: datetime,
    index: int,
) -> Card:
    card_id = CardId(
        _uuid(raw.get("id"), where=where, field="id", default=UUID(int=index + 1))
    )
    preset_id = PresetId(
        _uuid(
            raw.get("preset_id"),
            where=where,
            field="preset_id",
            default=default_preset,
        )
    )
    state = _state(raw.get("state", "new"), where=where)
    step = _optional_int(raw.get("step"), where=where, field="step")
    if state is State.NEW and step is None:
        step = 0
    due = (
        parse_datetime(raw["due"], where=where, field="due")
        if raw.get("due") is not None
        else now
    )
    last_review = (
        parse_datetime(raw["last_review"], where=where, field="last_review")
        if raw.get("last_review") is not None
        else None
    )
    created = (
        parse_datetime(raw["created_at"], where=where, field="created_at")
        if raw.get("created_at") is not None
        else now
    )
    updated = (
        parse_datetime(raw["updated_at"], where=where, field="updated_at")
        if raw.get("updated_at") is not None
        else now
    )
    return Card(
        id=card_id,
        user_id=user_id,
        preset_id=preset_id,
        state=state,
        step=step,
        stability=_optional_float(raw.get("stability"), where=where, field="stability"),
        difficulty=_optional_float(
            raw.get("difficulty"), where=where, field="difficulty"
        ),
        due=due,
        last_review=last_review,
        created_at=created,
        updated_at=updated,
        reps=parse_int(raw.get("reps", 0), where=where, field="reps"),
        lapses=parse_int(raw.get("lapses", 0), where=where, field="lapses"),
        retention_override=_optional_float(
            raw.get("retention_override"), where=where, field="retention_override"
        ),
        version=parse_int(raw.get("version", 0), where=where, field="version"),
    )


def load_deck(path: Path, *, now: datetime | None = None) -> Deck:
    """Read a deck export and seed an in-memory store."""
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise CliInputError(f"{path}: expected a JSON object")
    version = payload.get("schema_version", 1)
    if version != SCHEMA_VERSION:
        raise CliInputError(
            f"{path}: unsupported schema_version {version!r}; expected {SCHEMA_VERSION}"
        )

    deck_now = (
        now
        or (
            parse_datetime(payload["now"], where=str(path), field="now")
            if payload.get("now") is not None
            else _DEFAULT_NOW
        )
    )
    user_id = UserId(
        _uuid(payload.get("user_id"), where=str(path), field="user_id", default=UUID(int=0))
    )
    raw_settings = payload.get("settings", {})
    settings_map = _mapping(raw_settings, where=str(path), field="settings")
    settings = UserSettings(
        user_id=user_id,
        timezone=str(settings_map.get("timezone", "UTC")),
        day_start_hour=parse_int(
            settings_map.get("day_start_hour", 4),
            where=str(path),
            field="settings.day_start_hour",
        ),
    )

    raw_presets = _sequence(payload.get("presets", []), where=str(path), field="presets")
    if raw_presets:
        presets = tuple(
            _parse_preset(
                _mapping(raw, where=f"{path}: preset {index}", field="preset"),
                where=f"{path}: preset {index}",
                user_id=user_id,
                now=deck_now,
                index=index,
            )
            for index, raw in enumerate(raw_presets)
        )
    else:
        presets = (SchedulingPreset.default(user_id, now=deck_now),)

    raw_cards = _sequence(payload.get("cards", []), where=str(path), field="cards")
    cards = tuple(
        _parse_card(
            _mapping(raw, where=f"{path}: card {index}", field="card"),
            where=f"{path}: card {index}",
            user_id=user_id,
            default_preset=presets[0].id,
            now=deck_now,
            index=index,
        )
        for index, raw in enumerate(raw_cards)
    )

    store = MemoryStore()
    factory = MemoryUnitOfWorkFactory(store)
    with factory() as uow:
        uow.settings.save(settings, expected_version=0)
        for preset in presets:
            uow.presets.add(user_id, preset)
        for card in cards:
            uow.cards.add(user_id, card)
        uow.commit()
    return Deck(
        uow_factory=factory,
        user_id=user_id,
        settings=settings,
        presets=presets,
        cards=cards,
        now=deck_now,
    )
