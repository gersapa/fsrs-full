"""Small in-memory CLI demo.

Each invocation is self-contained: it seeds a user, a default preset, settings,
and five new cards, then runs one command. It is a smoke surface for the
services, not a persistent application.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, is_dataclass
from datetime import UTC, date, datetime
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from fsrs_core.adapters.fsrs import PyFsrsEngine
from fsrs_core.adapters.memory import MemoryStore, MemoryUnitOfWorkFactory
from fsrs_core.application import QueueService, ReviewService, StatsService
from fsrs_core.domain import Card, SchedulingPreset, StatsSummary, UserSettings
from fsrs_core.kernel.clock import FixedClock
from fsrs_core.kernel.enums import Rating
from fsrs_core.kernel.ids import CardId, UserId
from fsrs_core.kernel.study_day import StudyDay

_RATINGS = {
    "again": Rating.AGAIN,
    "hard": Rating.HARD,
    "good": Rating.GOOD,
    "easy": Rating.EASY,
}


def _json_default(value: object) -> object:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, StudyDay):
        return str(value)
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"cannot serialise {type(value).__name__}")


def _to_dict(value: object) -> object:
    if is_dataclass(value) and not isinstance(value, type):
        return {key: _to_dict(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): _to_dict(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_dict(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date, UUID, StudyDay)):
        return _json_default(value)
    return value


def _print(payload: object, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, default=_json_default))
    else:
        print(json.dumps(payload, indent=2, default=_json_default))


def _parse_now(value: str | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("--now must include a timezone offset")
    return parsed.astimezone(UTC)


def _build(args: argparse.Namespace) -> tuple[Any, Any, Any, Any, Any, Any]:
    now = _parse_now(args.now)
    store = MemoryStore()
    factory = MemoryUnitOfWorkFactory(store)
    user = UserId(uuid4())
    preset = SchedulingPreset.default(user, now=now)
    if args.no_fuzz:
        preset = preset.with_scheduler(preset.scheduler.with_fuzzing(False), now=now)
    settings = UserSettings(
        user_id=user,
        timezone=args.timezone,
        day_start_hour=args.day_start_hour,
    )
    cards = [Card.new(user, preset.id, now) for _ in range(5)]
    with factory() as uow:
        uow.presets.add(user, preset)
        uow.settings.save(settings, expected_version=0)
        for card in cards:
            uow.cards.add(user, card)
        uow.commit()

    clock = FixedClock(now)
    engine = PyFsrsEngine()
    return (
        factory,
        user,
        cards,
        ReviewService(factory, engine, clock),
        QueueService(factory, clock),
        StatsService(factory, clock),
    )


def _first_card(
    factory: MemoryUnitOfWorkFactory,
    user: UserId,
    queue: QueueService,
    cards: list[Card],
) -> CardId:
    snapshot = queue.get_queue(user)
    if snapshot.items:
        return snapshot.items[0].card.id
    with factory() as uow:
        pending = uow.cards.list_new_cards(user, limit=1)
    if pending:
        return pending[0].id
    return cards[0].id


def _queue_payload(snapshot: object) -> object:
    return _to_dict(snapshot)


def _stats_payload(summary: StatsSummary) -> dict[str, object]:
    retention = summary.retention
    counts = retention.counts
    return {
        "retention": {
            "from_day": str(retention.from_day),
            "to_day": str(retention.to_day),
            "include_learning": retention.include_learning,
            "counts": {
                "again": counts.again,
                "hard": counts.hard,
                "good": counts.good,
                "easy": counts.easy,
                "total": counts.total,
            },
            "retention": retention.retention,
        },
        "workload": _to_dict(summary.workload),
        "interval_distribution": _to_dict(summary.interval_distribution),
        "lapses": {
            "reviews": summary.lapses.reviews,
            "lapses": summary.lapses.lapses,
            "lapse_rate": summary.lapses.lapse_rate,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fsrs-demo", description=__doc__)
    parser.add_argument("--now", help="ISO-8601 instant with offset, e.g. 2026-10-30T09:00:00Z")
    parser.add_argument("--timezone", default="Europe/Berlin", help="IANA timezone")
    parser.add_argument("--day-start-hour", type=int, default=4)
    parser.add_argument("--no-fuzz", action="store_true", help="disable FSRS interval fuzz")
    parser.add_argument("--json", action="store_true", help="compact JSON output")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("queue", help="show the current queue")
    preview = sub.add_parser("preview", help="preview all four ratings for a card")
    preview.add_argument("--card", help="card UUID (default: first queued card)")
    review = sub.add_parser("review", help="submit one review")
    review.add_argument("--card", help="card UUID (default: first queued card)")
    review.add_argument("--rating", choices=tuple(_RATINGS), default="good")
    review.add_argument("--duration-ms", type=int, default=None)
    stats = sub.add_parser("stats", help="show retention/workload summary")
    stats.add_argument("--days", type=int, default=30)

    args = parser.parse_args(argv)
    factory, user, cards, review_service, queue_service, stats_service = _build(args)

    if args.command == "queue":
        snapshot = queue_service.get_queue(user)
        _print(_queue_payload(snapshot), as_json=args.json)
        return 0

    if args.command == "preview":
        card_id = CardId(UUID(args.card)) if args.card else _first_card(
            factory, user, queue_service, cards
        )
        preview_result = review_service.preview(user, card_id)
        _print(_to_dict(preview_result), as_json=args.json)
        return 0

    if args.command == "review":
        card_id = CardId(UUID(args.card)) if args.card else _first_card(
            factory, user, queue_service, cards
        )
        result = review_service.submit(
            user,
            card_id,
            _RATINGS[args.rating],
            duration_ms=args.duration_ms,
        )
        _print(_to_dict(result), as_json=args.json)
        return 0

    if args.command == "stats":
        now = _parse_now(args.now)
        today = StudyDay(now.date())
        result = stats_service.summary(
            user,
            from_day=today.add_days(-(args.days - 1)),
            to_day=today,
        )
        _print(_stats_payload(result), as_json=args.json)
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
