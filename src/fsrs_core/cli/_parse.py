"""Shared strict parsers for the command-line input formats."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_DURATION_UNITS: dict[str, int] = {
    "s": 1,
    "m": 60,
    "h": 3_600,
    "d": 86_400,
    "w": 604_800,
}


class CliInputError(ValueError):
    """The input file or configuration cannot be used; exit code 2."""


def read_text(path: Path) -> str:
    try:
        # ``utf-8-sig`` strips a byte-order mark if the exporter wrote one.
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CliInputError(f"cannot read {path}: {exc.strerror or exc}") from exc


def read_json(path: Path) -> Any:
    text = read_text(path)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CliInputError(
            f"{path}: invalid JSON at line {exc.lineno}: {exc.msg}"
        ) from exc


def parse_int(value: object, *, where: str, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise CliInputError(f"{where}: field {field!r} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise CliInputError(f"{where}: field {field!r} must be an integer") from exc


def parse_float(value: object, *, where: str, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise CliInputError(f"{where}: field {field!r} must be a number")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise CliInputError(f"{where}: field {field!r} must be a number") from exc
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        raise CliInputError(f"{where}: field {field!r} must be finite")
    return parsed


def parse_datetime(value: object, *, where: str, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise CliInputError(f"{where}: field {field!r} must be an ISO-8601 string")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise CliInputError(
            f"{where}: field {field!r} is not a valid ISO-8601 timestamp: {value!r}"
        ) from exc
    # A naive timestamp is read as UTC rather than rejected: exports from local
    # time zones are common, and the alternative is a silent reordering.
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_duration(value: object, *, where: str, field: str) -> timedelta:
    if isinstance(value, bool):
        raise CliInputError(f"{where}: {field!r} contains an invalid duration")
    if isinstance(value, (int, float)):
        return timedelta(seconds=float(value))
    if not isinstance(value, str) or not value.strip():
        raise CliInputError(f"{where}: {field!r} contains an invalid duration")
    text = value.strip().lower()
    unit = _DURATION_UNITS.get(text[-1], 1)
    amount = text[:-1] if text[-1] in _DURATION_UNITS else text
    try:
        seconds = float(amount) * unit
    except ValueError as exc:
        raise CliInputError(
            f"{where}: {field!r} contains an invalid duration {value!r}"
        ) from exc
    return timedelta(seconds=seconds)


def parse_steps(value: object, *, where: str, field: str) -> tuple[timedelta, ...]:
    if not isinstance(value, list):
        raise CliInputError(f"{where}: {field!r} must be an array of durations")
    return tuple(parse_duration(item, where=where, field=field) for item in value)
