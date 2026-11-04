"""Generate the cross-language CLI fixture.

Run once from the project root::

    uv run python scripts/generate_cli_fixture.py

Writes ``tests/integration/fixtures/reviews_5000.jsonl``: 5,000 reviews over 200
cards, deterministic, with a realistic rating skew and a same-day cluster. The
corpus is large enough that ``fsrs 6.6.2`` actually trains instead of returning
its defaults, which is what makes the Python/Rust CLI comparison meaningful.

``tests/integration/fixtures/reviews_5000_parameters.json`` is produced from
this file by the Python CLI (``fsrs-full optimize --format json``); see
``docs/plans/progress/phase-5.md``.
"""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

SEED = 20260505
LOG_COUNT = 5_000
CARD_COUNT = 200
START = datetime(2024, 1, 1, 9, 0, tzinfo=UTC)

#: Same distribution as the Phase 3 optimizer corpora: Again 10%, Hard 15%,
#: Good 60%, Easy 15%.
RATING_WEIGHTS = ((1, 0.10), (2, 0.15), (3, 0.60), (4, 0.15))
SAME_DAY_FRACTION = 0.35
POSITIVE_GAPS = (1, 1, 1, 2, 2, 3, 3, 4, 5, 7, 7, 10, 14, 21, 30, 45, 60)

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "integration" / "fixtures"
OUTPUT = FIXTURES / "reviews_5000.jsonl"


def rating(rng: random.Random) -> int:
    draw = rng.random()
    cumulative = 0.0
    for value, weight in RATING_WEIGHTS:
        cumulative += weight
        if draw < cumulative:
            return value
    return 4


def gap(rng: random.Random) -> int:
    if rng.random() < SAME_DAY_FRACTION:
        return 0
    return POSITIVE_GAPS[rng.randrange(len(POSITIVE_GAPS))]


def review_counts(rng: random.Random) -> list[int]:
    counts = [1] * CARD_COUNT
    for _ in range(LOG_COUNT - CARD_COUNT):
        counts[rng.randrange(CARD_COUNT)] += 1
    return counts


def main() -> None:
    rng = random.Random(SEED)
    rows: list[dict[str, object]] = []

    for card_index, count in enumerate(review_counts(rng)):
        at = START + timedelta(days=card_index)
        for _ in range(count):
            elapsed = gap(rng)
            at = at + timedelta(days=elapsed)
            rows.append(
                {
                    "card_id": card_index,
                    "rating": rating(rng),
                    "review_time": at.isoformat(),
                    "elapsed_study_days": elapsed,
                    "duration_ms": rng.randrange(500, 30_000),
                }
            )

    FIXTURES.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")))
            handle.write("\n")

    print(f"{OUTPUT}: {len(rows)} reviews, {CARD_COUNT} cards")


if __name__ == "__main__":
    main()
