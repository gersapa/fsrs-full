"""``fsrs-full``: the FSRS-6 scheduling and optimization command line.

Two command-line surfaces live here and in ``crates/fsrs-full-cli``. Both read the
same JSONL review export and answer the same two questions -- "what are the
fitted parameters" and "is an optimization due" -- so the two binaries can be
diffed against each other (see ``tests/integration/test_cli_optimize.py`` and
``crates/fsrs-full-cli/tests/cli.rs``).

Commands
--------

``optimize``
    Fit the 21 FSRS-6 weights from a review export and print them together with
    the review/card counts and the optimization policy block. The result is
    *not* persisted and no card is rescheduled: applying a vector to a preset is
    the caller's decision.

``status``
    Report the optimization policy only: whether a fit is possible, recommended
    and due. This is a different question from ``optimize`` and it never runs the
    fit.

``schedule``
    Show the four-rating preview for one card under one configuration.

``compare``
    Dev-only differential run against py-fsrs (scheduler) and
    ``fsrs-rs-python`` (optimizer). Imported lazily, so the commands above never
    pay for it.

``selfcheck``
    A built-in parity smoke test with hard-coded reference values. Needs no
    dev dependency.

Input schema
------------

JSONL: one object per line with ``card_id``, ``rating``, ``review_time``,
``elapsed_study_days`` and an optional ``duration_ms``. CSV: the same column
names, with ``review_time`` as ISO-8601. ``card_id`` is an integer here: the
export is a flat file, not the app's database, and both CLIs must group it
identically.

Exit codes
----------

======  ======================================================================
``0``   success
``1``   insufficient review history (too few reviews, or no positive gap)
``2``   invalid input (unreadable file, malformed row, bad configuration)
``3``   the native extension, or a dev-only compare dependency, cannot load
``4``   a verification command found a mismatch (``compare``, ``selfcheck``)
======  ======================================================================
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from fsrs_core.application.optimizer_service import OptimizerService
from fsrs_core.cli._exit import (
    EXIT_INSUFFICIENT_HISTORY,
    EXIT_INVALID_INPUT,
    EXIT_MODULE_MISSING,
    EXIT_OK,
)
from fsrs_core.domain.card import Card
from fsrs_core.domain.config import SchedulerConfig
from fsrs_core.domain.optimizer import OptimizationOutcome, OptimizationStatus
from fsrs_core.domain.overrides import RetentionSource
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import InsufficientReviewHistory, ValidationError
from fsrs_core.kernel.ids import CardId, PresetId, ReviewLogId, UserId
from fsrs_core.kernel.study_day import StudyDay

if TYPE_CHECKING:  # pragma: no cover - typing only, never imported at run time
    from fsrs_core.adapters.fsrs.engine import RustFsrsEngine

#: Copied from ``docs/plans/optimizer-reference.md`` section 4. The *caller*
#: short-circuits with this message before asking the adapter to fit; the adapter
#: itself raises ``"{n} reviews; at least 400 are required"``. The CLI is a
#: caller, so its pre-flight uses the caller-side wording.
MIN_OPTIMIZATION_REVIEWS: Final = 400

#: Fixed instant used for a brand-new card, whose schedule does not depend on a
#: previous review. Never the wall clock: command output must be reproducible.
FIXED_AT: Final = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)

_REQUIRED_FIELDS: Final = ("card_id", "rating", "review_time", "elapsed_study_days")

_DURATION_UNITS: Final = {
    "s": 1,
    "m": 60,
    "h": 3_600,
    "d": 86_400,
    "w": 604_800,
}

_STATE_NAMES: Final = {
    "new": State.NEW,
    "learning": State.LEARNING,
    "review": State.REVIEW,
    "relearning": State.RELEARNING,
}


class CliInputError(ValueError):
    """The input file or configuration cannot be used; exit code 2."""


# --------------------------------------------------------------------------- #
# Review export parsing
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class _Row:
    """One validated review row."""

    card_id: int
    rating: int
    review_time: datetime
    elapsed_study_days: int
    duration_ms: int | None


def _read_text(path: Path) -> str:
    try:
        # ``utf-8-sig`` strips a byte-order mark if the exporter wrote one.
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CliInputError(f"cannot read {path}: {exc.strerror or exc}") from exc


def _read_jsonl(path: Path) -> list[tuple[int, Mapping[str, Any]]]:
    rows: list[tuple[int, Mapping[str, Any]]] = []
    for number, line in enumerate(_read_text(path).splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload: Any = json.loads(line)
        except json.JSONDecodeError as exc:
            raise CliInputError(
                f"{path}: line {number}: invalid JSON: {exc.msg}"
            ) from exc
        if not isinstance(payload, dict):
            raise CliInputError(f"{path}: line {number}: expected a JSON object")
        rows.append((number, payload))
    return rows


def _read_csv(path: Path) -> list[tuple[int, Mapping[str, Any]]]:
    try:
        handle = path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise CliInputError(f"cannot read {path}: {exc.strerror or exc}") from exc

    rows: list[tuple[int, Mapping[str, Any]]] = []
    with handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise CliInputError(f"{path}: missing CSV header row")
        for row in reader:
            rows.append((reader.line_num, dict(row)))
    return rows


def _read_rows(path: Path) -> list[tuple[int, Mapping[str, Any]]]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return _read_csv(path)
    if suffix in (".jsonl", ".ndjson"):
        return _read_jsonl(path)
    raise CliInputError(
        f"{path}: unsupported extension {suffix!r}; expected .jsonl, .ndjson or .csv"
    )


def _parse_int(value: object, *, where: str, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise CliInputError(f"{where}: field {field!r} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise CliInputError(f"{where}: field {field!r} must be an integer") from exc


def _parse_float(value: object, *, where: str, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise CliInputError(f"{where}: field {field!r} must be a number")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise CliInputError(f"{where}: field {field!r} must be a number") from exc
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        raise CliInputError(f"{where}: field {field!r} must be finite")
    return parsed


def _parse_datetime(value: object, *, where: str, field: str) -> datetime:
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


def _parse_row(row: Mapping[str, Any], *, line: int, path: Path) -> _Row:
    where = f"{path}: line {line}"
    for field in _REQUIRED_FIELDS:
        value = row.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            raise CliInputError(f"{where}: missing required field {field!r}")

    card_id = _parse_int(row["card_id"], where=where, field="card_id")
    if not 0 <= card_id < 1 << 128:
        raise CliInputError(f"{where}: field 'card_id' must be in [0, 2**128)")

    rating = _parse_int(row["rating"], where=where, field="rating")
    if not 1 <= rating <= 4:
        raise CliInputError(f"{where}: field 'rating' must be between 1 and 4")

    elapsed = _parse_int(
        row["elapsed_study_days"], where=where, field="elapsed_study_days"
    )
    if elapsed < 0:
        raise CliInputError(
            f"{where}: field 'elapsed_study_days' must be non-negative"
        )

    duration: int | None = None
    raw_duration = row.get("duration_ms")
    if raw_duration is not None and not (
        isinstance(raw_duration, str) and not raw_duration.strip()
    ):
        duration = _parse_int(raw_duration, where=where, field="duration_ms")
        if duration < 0:
            raise CliInputError(f"{where}: field 'duration_ms' must be non-negative")

    return _Row(
        card_id=card_id,
        rating=rating,
        review_time=_parse_datetime(
            row["review_time"], where=where, field="review_time"
        ),
        elapsed_study_days=elapsed,
        duration_ms=duration,
    )


def _review_log(row: _Row, index: int) -> ReviewLog:
    """Wrap one export row in the domain ``ReviewLog``.

    Only five fields are read by the optimizer: ``card_id``, ``rating``,
    ``review_time``, ``elapsed_study_days`` and the ordering tiebreak ``id``. The
    remaining columns are filled with values that satisfy ``ReviewLog``'s
    invariants so the same domain type travels through the same code path as a
    stored log; nothing here is persisted or shown.

    ``id`` is the row's position in the file, so two reviews of one card that
    share an instant keep file order -- the export has no log UUID to sort by.
    """
    return ReviewLog(
        id=ReviewLogId(UUID(int=index + 1)),
        user_id=UserId(UUID(int=0)),
        card_id=CardId(UUID(int=row.card_id)),
        preset_id=PresetId(UUID(int=0)),
        preset_version=1,
        sequence=index,
        parameters_hash="cli",
        rating=Rating(row.rating),
        review_time=row.review_time,
        study_day=StudyDay(row.review_time.date()),
        timezone="UTC",
        day_start_hour=0,
        utc_offset_minutes=0,
        elapsed_study_days=row.elapsed_study_days,
        elapsed_engine_days=row.elapsed_study_days,
        effective_desired_retention=0.9,
        retention_source=RetentionSource.PRESET,
        state_before=State.REVIEW,
        step_before=None,
        stability_before=1.0,
        difficulty_before=5.0,
        state_after=State.REVIEW,
        step_after=None,
        stability_after=1.0,
        difficulty_after=5.0,
        scheduled_interval_days=1,
        scheduled_interval_seconds=86_400,
        duration_ms=row.duration_ms,
        created_at=row.review_time,
    )


def load_review_logs(path: Path) -> list[ReviewLog]:
    """Read a JSONL or CSV export into domain review logs, in file order."""
    rows = _read_rows(path)
    return [
        _review_log(_parse_row(row, line=line, path=path), index)
        for index, (line, row) in enumerate(rows)
    ]


# --------------------------------------------------------------------------- #
# JSON helpers
# --------------------------------------------------------------------------- #


def _read_json(path: Path) -> Any:
    text = _read_text(path)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CliInputError(f"{path}: invalid JSON at line {exc.lineno}: {exc.msg}") from exc


def _load_parameters(path: str | None) -> tuple[float, ...]:
    """Load a 21-weight vector from ``--current-params``, or use the defaults."""
    if path is None:
        return DEFAULT_FSRS6_PARAMETERS
    payload = _read_json(Path(path))
    if isinstance(payload, dict):
        payload = payload.get("parameters", payload.get("weights"))
    if not isinstance(payload, list):
        raise CliInputError(f"{path}: expected a JSON array of 21 numbers")
    values = [
        _parse_float(value, where=str(path), field=f"parameters[{index}]")
        for index, value in enumerate(payload)
    ]
    if len(values) != 21:
        raise CliInputError(
            f"{path}: expected 21 parameters, got {len(values)}"
        )
    return tuple(values)


def _load_config(path: Path) -> SchedulerConfig:
    """Build a :class:`SchedulerConfig` from a config JSON document.

    Durations are accepted as seconds (numbers) or as suffixed strings
    (``"1m"``, ``"10m"``, ``"1d"``). Fuzzing defaults to **off** so that the
    ``schedule`` command is reproducible.
    """
    payload = _read_json(path)
    if not isinstance(payload, dict):
        raise CliInputError(f"{path}: expected a JSON object")

    raw_parameters = payload.get("parameters", payload.get("weights"))
    if raw_parameters is None:
        parameters = DEFAULT_FSRS6_PARAMETERS
    elif isinstance(raw_parameters, list):
        parameters = tuple(
            _parse_float(value, where=str(path), field=f"parameters[{index}]")
            for index, value in enumerate(raw_parameters)
        )
    else:
        raise CliInputError(f"{path}: 'parameters' must be an array of 21 numbers")

    retention = _parse_float(
        payload.get("desired_retention", payload.get("retention", 0.9)),
        where=str(path),
        field="desired_retention",
    )
    learning_steps = _parse_steps(
        payload.get("learning_steps", ["1m", "10m"]), where=str(path), field="learning_steps"
    )
    relearning_steps = _parse_steps(
        payload.get("relearning_steps", ["10m"]),
        where=str(path),
        field="relearning_steps",
    )
    maximum_interval = _parse_int(
        payload.get("maximum_interval", 36_500),
        where=str(path),
        field="maximum_interval",
    )
    enable_fuzzing = payload.get("enable_fuzzing", False)
    if not isinstance(enable_fuzzing, bool):
        raise CliInputError(f"{path}: 'enable_fuzzing' must be a boolean")

    return SchedulerConfig(
        parameters=parameters,
        desired_retention=retention,
        learning_steps=learning_steps,
        relearning_steps=relearning_steps,
        maximum_interval=maximum_interval,
        enable_fuzzing=enable_fuzzing,
    )


def _parse_steps(value: object, *, where: str, field: str) -> tuple[timedelta, ...]:
    if not isinstance(value, list):
        raise CliInputError(f"{where}: {field!r} must be an array of durations")
    return tuple(_parse_duration(item, where=where, field=field) for item in value)


def _parse_duration(value: object, *, where: str, field: str) -> timedelta:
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


# --------------------------------------------------------------------------- #
# Formatting
# --------------------------------------------------------------------------- #


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _status_mapping(status: OptimizationStatus) -> dict[str, int | bool]:
    return {
        "review_count": status.review_count,
        "card_count": status.card_count,
        "can_optimize": status.can_optimize,
        "recommended": status.recommended,
        "is_due": status.is_due,
        "reviews_since_last": status.reviews_since_last,
        "next_due_at_review_count": status.next_due_at_review_count,
    }


def _params_lines(parameters: Sequence[float]) -> list[str]:
    return [f"  w[{index}] = {value!r}" for index, value in enumerate(parameters)]


def _status_lines(status: OptimizationStatus, indent: str = "  ") -> list[str]:
    return [
        f"{indent}review_count: {status.review_count}",
        f"{indent}card_count: {status.card_count}",
        f"{indent}can_optimize: {_bool(status.can_optimize)}",
        f"{indent}recommended: {_bool(status.recommended)}",
        f"{indent}is_due: {_bool(status.is_due)}",
        f"{indent}reviews_since_last: {status.reviews_since_last}",
        f"{indent}next_due_at_review_count: {status.next_due_at_review_count}",
    ]


def _insufficient_message(review_count: int) -> str:
    return (
        f"needs at least {MIN_OPTIMIZATION_REVIEWS} reviews for this preset; "
        f"found {review_count}"
    )


def _render_json(payload: object) -> str:
    # Keys sorted, list order untouched: the weight vector order is the format.
    return json.dumps(payload, indent=2, sort_keys=True)


def _emit(text: str, output: str | None) -> None:
    body = text if text.endswith("\n") else f"{text}\n"
    if output is None or output == "-":
        sys.stdout.write(body)
        return
    path = Path(output)
    try:
        path.write_text(body, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise CliInputError(f"cannot write {path}: {exc.strerror or exc}") from exc


# --------------------------------------------------------------------------- #
# Runtime (imported late so a missing extension is exit code 3, not a traceback)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class _Runtime:
    service: OptimizerService
    engine: RustFsrsEngine


def _load_runtime() -> _Runtime:
    from fsrs_core.adapters.fsrs.engine import RustFsrsEngine
    from fsrs_core.adapters.fsrs.optimizer import RustOptimizer

    return _Runtime(service=OptimizerService(RustOptimizer()), engine=RustFsrsEngine())


def _is_native_missing(exc: ImportError) -> bool:
    name = exc.name or ""
    return name == "fsrs_core._native" or name.startswith("fsrs_core._native.")


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


def _cmd_optimize(args: argparse.Namespace) -> int:
    runtime = _load_runtime()
    logs = load_review_logs(Path(args.logs))
    current = _load_parameters(args.current_params)

    status = runtime.service.status(
        logs, args.last_review_count, args.days_since_last
    )
    if not status.can_optimize:
        # The CLI is a caller: it reports the caller-side skip reason and never
        # asks the adapter to fit a corpus that cannot support one.
        print(f"fsrs-full: {_insufficient_message(len(logs))}", file=sys.stderr)
        return EXIT_INSUFFICIENT_HISTORY

    outcome = runtime.service.optimize(
        logs, current, args.last_review_count, args.days_since_last
    )
    payload = _optimize_payload(outcome, args.preset)
    text = (
        _render_json(payload)
        if args.format == "json"
        else "\n".join(_optimize_lines(outcome, args.preset))
    )
    _emit(text, args.output)
    return EXIT_OK


def _optimize_payload(outcome: OptimizationOutcome, preset: str | None) -> dict[str, Any]:
    return {
        "preset": preset,
        "parameters": list(outcome.fit.parameters),
        "previous_parameters": list(outcome.previous_parameters),
        "review_count": outcome.fit.review_count,
        "card_count": outcome.fit.card_count,
        "duration_ms": outcome.fit.duration_ms,
        "status": _status_mapping(outcome.status),
    }


def _optimize_lines(outcome: OptimizationOutcome, preset: str | None) -> list[str]:
    return [
        f"preset: {preset or '(none)'}",
        f"review_count: {outcome.fit.review_count}",
        f"card_count: {outcome.fit.card_count}",
        f"duration_ms: {outcome.fit.duration_ms}",
        "parameters:",
        *_params_lines(outcome.fit.parameters),
        "status:",
        *_status_lines(outcome.status),
        "previous_parameters:",
        *_params_lines(outcome.previous_parameters),
    ]


def _cmd_status(args: argparse.Namespace) -> int:
    runtime = _load_runtime()
    logs = load_review_logs(Path(args.logs))
    status = runtime.service.status(
        logs, args.last_review_count, args.days_since_last
    )
    payload = _status_payload(status, args.preset)
    text = (
        _render_json(payload)
        if args.format == "json"
        else "\n".join(_status_command_lines(status, args.preset))
    )
    _emit(text, args.output)
    # Reporting is not failing: a corpus below 400 reviews is a state, not an
    # error. ``optimize`` is where insufficient history becomes exit code 1.
    return EXIT_OK


def _status_payload(status: OptimizationStatus, preset: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"preset": preset, **_status_mapping(status)}
    payload["skip_reason"] = (
        None if status.can_optimize else _insufficient_message(status.review_count)
    )
    return payload


def _status_command_lines(status: OptimizationStatus, preset: str | None) -> list[str]:
    lines = [f"preset: {preset or '(none)'}", *_status_lines(status, indent="")]
    if not status.can_optimize:
        lines.append(f"skip_reason: {_insufficient_message(status.review_count)}")
    return lines


def _cmd_schedule(args: argparse.Namespace) -> int:
    runtime = _load_runtime()
    if args.elapsed_days < 0:
        raise CliInputError("--elapsed-days must be non-negative")
    config = _load_config(Path(args.config))
    runtime.engine.validate_config(config)

    card, at = _load_card(Path(args.card), elapsed_days=args.elapsed_days)
    retrievability = runtime.engine.retrievability(
        card, at, args.elapsed_days, config
    )
    outcomes = runtime.engine.preview(
        card, at, args.elapsed_days, args.elapsed_days, config
    )

    selected = Rating(args.rating)
    lines = [
        f"selected_rating: {selected.name}",
        f"at: {at.isoformat()}",
        f"elapsed_engine_days: {args.elapsed_days}",
        f"retrievability: {retrievability!r}",
        (
            f"{'rating':<6} {'state_after':<10} {'step':<4} {'stability':<22} "
            f"{'difficulty':<22} {'interval_days':>13} {'interval_seconds':>16}  due_raw"
        ),
    ]
    for rating in Rating:
        outcome = outcomes[rating]
        step = "-" if outcome.step_after is None else str(outcome.step_after)
        lines.append(
            f"{rating.name:<6} {outcome.state_after.name:<10} {step:<4} "
            f"{outcome.stability_after!r:<22} {outcome.difficulty_after!r:<22} "
            f"{outcome.interval_days:>13} {outcome.interval_seconds:>16}  "
            f"{outcome.due_raw.isoformat()}"
        )
    _emit("\n".join(lines), args.output)
    return EXIT_OK


def _load_card(path: Path, *, elapsed_days: int) -> tuple[Card, datetime]:
    """Materialise the card JSON the ``schedule`` command takes."""
    payload = _read_json(path)
    if not isinstance(payload, dict):
        raise CliInputError(f"{path}: expected a JSON object")

    state = _parse_state(payload.get("state", 0), where=str(path))
    raw_step = payload.get("step")
    step = (
        None
        if raw_step is None
        else _parse_int(raw_step, where=str(path), field="step")
    )
    stability = _optional_float(payload, "stability", where=str(path))
    difficulty = _optional_float(payload, "difficulty", where=str(path))
    raw_last_review = payload.get("last_review")
    last_review = (
        None
        if raw_last_review is None
        else _parse_datetime(raw_last_review, where=str(path), field="last_review")
    )

    if state is State.NEW:
        at = FIXED_AT
        if last_review is not None:
            raise CliInputError(f"{path}: a NEW card cannot have a last_review")
        step = 0
    else:
        if last_review is None:
            raise CliInputError(
                f"{path}: a {state.name} card requires a last_review timestamp"
            )
        at = last_review + timedelta(days=elapsed_days)

    card = Card(
        id=CardId(UUID(int=1)),
        user_id=UserId(UUID(int=0)),
        preset_id=PresetId(UUID(int=0)),
        state=state,
        step=step,
        stability=stability,
        difficulty=difficulty,
        due=at,
        last_review=last_review,
        created_at=last_review or at,
        updated_at=at,
        reps=0 if state is State.NEW else 1,
    )
    return card, at


def _optional_float(payload: Mapping[str, Any], field: str, *, where: str) -> float | None:
    value = payload.get(field)
    if value is None:
        return None
    return _parse_float(value, where=where, field=field)


def _parse_state(value: object, *, where: str) -> State:
    if isinstance(value, str):
        state = _STATE_NAMES.get(value.strip().lower())
        if state is None:
            raise CliInputError(
                f"{where}: 'state' must be one of {sorted(_STATE_NAMES)} or 0..3"
            )
        return state
    number = _parse_int(value, where=where, field="state")
    if not 0 <= number <= 3:
        raise CliInputError(f"{where}: 'state' must be between 0 and 3")
    return State(number)


def _cmd_compare(args: argparse.Namespace) -> int:
    logs = load_review_logs(Path(args.logs))
    current = _load_parameters(args.current_params)
    try:
        from fsrs_core.cli import compare

        return compare.run(logs, current)
    except ImportError as exc:
        if _is_native_missing(exc):
            raise
        print(
            "fsrs-full: compare needs the dev dependencies (py-fsrs, "
            f"fsrs-rs-python): {exc}",
            file=sys.stderr,
        )
        return EXIT_MODULE_MISSING


def _cmd_selfcheck(args: argparse.Namespace) -> int:
    del args
    runtime = _load_runtime()
    from fsrs_core.cli.selfcheck import run

    return run(runtime.engine)


# --------------------------------------------------------------------------- #
# Argument parsing and entry point
# --------------------------------------------------------------------------- #


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--output",
        metavar="FILE",
        default=None,
        help="write the result to FILE; '-' or omitted means stdout",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="output format (default: text)",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fsrs-full",
        description=(
            "FSRS-6 scheduling and parameter optimization, implemented in Rust."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    optimize = subparsers.add_parser(
        "optimize", help="fit the 21 FSRS-6 weights from a review export"
    )
    optimize.add_argument("--logs", required=True, metavar="FILE")
    optimize.add_argument(
        "--preset", default=None, metavar="ID", help="label echoed in the output"
    )
    optimize.add_argument(
        "--current-params",
        default=None,
        metavar="FILE",
        help="JSON array of the 21 weights currently in use (for the diff)",
    )
    optimize.add_argument("--last-review-count", type=int, default=None, metavar="N")
    optimize.add_argument("--days-since-last", type=int, default=None, metavar="N")
    _add_output_options(optimize)
    optimize.set_defaults(handler=_cmd_optimize)

    status = subparsers.add_parser(
        "status", help="report whether an optimization can run, is recommended and is due"
    )
    status.add_argument("--logs", required=True, metavar="FILE")
    status.add_argument(
        "--preset", default=None, metavar="ID", help="label echoed in the output"
    )
    status.add_argument("--last-review-count", type=int, default=None, metavar="N")
    status.add_argument("--days-since-last", type=int, default=None, metavar="N")
    _add_output_options(status)
    status.set_defaults(handler=_cmd_status)

    schedule = subparsers.add_parser(
        "schedule", help="preview the four ratings for one card"
    )
    schedule.add_argument("--card", required=True, metavar="FILE")
    schedule.add_argument(
        "--rating",
        type=int,
        choices=(1, 2, 3, 4),
        required=True,
        help="the rating being previewed (the table always shows all four)",
    )
    schedule.add_argument("--elapsed-days", type=int, required=True, metavar="N")
    schedule.add_argument("--config", required=True, metavar="FILE")
    schedule.add_argument("--output", metavar="FILE", default=None)
    schedule.set_defaults(handler=_cmd_schedule)

    compare = subparsers.add_parser(
        "compare", help="dev-only: diff against py-fsrs and fsrs-rs-python"
    )
    compare.add_argument("--logs", required=True, metavar="FILE")
    compare.add_argument("--against-reference", action="store_true", required=True)
    compare.add_argument("--current-params", default=None, metavar="FILE")
    compare.set_defaults(handler=_cmd_compare)

    selfcheck = subparsers.add_parser(
        "selfcheck", help="run the built-in scheduler parity smoke test"
    )
    selfcheck.set_defaults(handler=_cmd_selfcheck)

    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one command and return its exit code.

    ``--eval`` style callers (tests, the console script) pass ``argv``; the
    process entry point is the console script's ``sys.exit(main())``.
    """
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except CliInputError as exc:
        print(f"fsrs-full: {exc}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    except InsufficientReviewHistory as exc:
        # The adapter's own message, verbatim. Reaching here means the caller-side
        # pre-flight passed but the fit cannot run (no positive gap, bad length).
        print(f"fsrs-full: {exc}", file=sys.stderr)
        return EXIT_INSUFFICIENT_HISTORY
    except ValidationError as exc:
        # Bad configuration or a card JSON that violates a domain invariant.
        # Must come after ``InsufficientReviewHistory``, which is a
        # ``ValidationError`` itself.
        print(f"fsrs-full: {exc}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    except ImportError as exc:
        if not _is_native_missing(exc):
            raise
        print(
            "fsrs-full: the native extension is not built; run "
            f"`uv run maturin develop`. ({exc})",
            file=sys.stderr,
        )
        return EXIT_MODULE_MISSING


if __name__ == "__main__":
    raise SystemExit(main())
