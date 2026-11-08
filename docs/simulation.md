# Simulation, workload forecasting and retention experiments

`fsrs-full` can project what a deck will cost, compare retention choices, run
what-if scenarios and generate synthetic review histories. All of it is
read-only: a forecast never schedules a card, never writes a review log and never
changes a preset.

## Two engines, one vocabulary

| Engine | What it does | When to use it |
|---|---|---|
| **Schedule** | Drives the real `SchedulerEngine` day by day. Honours learning/relearning steps, study days, DST, daily limits and new-card introduction. | Default for forecasts and what-if scenarios. This is what the product will actually do. |
| **Upstream** | Wraps `fsrs 6.6.2`'s aggregate simulator (`simulate`, `expected_workload`, `optimal_retention`). Fast, f32, seeded. | Large retention sweeps and the official efficiency optimum. It has no timezone, DST or real step delays, so it is labelled separately. |

Every result carries `method` and `assumptions`. The two are never averaged.

## Outcome modes

`ForecastRequest.ratings` selects how a review outcome is chosen:

- `good` — every review succeeds. Fast, deterministic, optimistic; useful for a
  stable baseline.
- `profile` — samples first-review ratings, recall (Bernoulli with the card's
  retrievability) and same-day step transitions from a `SimulationProfile`.
  Seeded and reproducible. `replicates > 1` averages independent runs.

The default profile is copied from `fsrs 6.6.2`; a future version will calibrate
it from the user's own logs with `extract_simulator_config`.

## Python API

```python
from fsrs_core.application import ForecastService
from fsrs_core.adapters.fsrs import PyFsrsEngine, RustSimulationEngine
from fsrs_core.domain.simulation import ForecastRequest, RetentionConstraint

service = ForecastService(
    uow_factory,
    PyFsrsEngine(),
    clock,
    simulation_engine=RustSimulationEngine(),  # enables the upstream path
)

forecast = service.forecast(user_id, ForecastRequest(horizon_days=90))
print(forecast.mean_reviews_per_day, forecast.peak_reviews_per_day)
print(forecast.overloaded_days)

comparison = service.compare_retentions(
    user_id,
    retentions=(0.80, 0.85, 0.90),
    horizon_days=365,
    constraint=RetentionConstraint(max_seconds_per_day=30 * 60),
)
print(comparison.official_optimum)      # official efficiency optimum
print(comparison.recommended)           # highest retention that fits the budget
```

`method="upstream"` selects the aggregate simulator, `method="both"` returns the
schedule and upstream blocks side by side with a divergence dictionary. The two
are never averaged.

`ForecastService` depends only on ports and domain objects. It loads cards with
the existing paginated repository queries (`list_due_cards`, `list_new_cards`);
there is no new persistence query and no schema change.

## What the forecast says

`WorkloadForecast` contains:

- `days` — one `ProjectedDay` per study day: new cards introduced, learning and
  review reviews, estimated seconds, overdue reviews, overloaded flag.
- `static_forecast` — the raw due-date projection that `StatsService.workload`
  already produces, kept alongside the simulated one so the difference is
  visible.
- `total_reviews`, mean/peak per day, total seconds, overloaded days.
- `truncated`, `backlog_at_end`, `pending_new_at_end` — a finite horizon must not
  hide an unbounded backlog. A truncated scenario is never "feasible".
- `assumptions` — review hour, fuzzing off, daily limits on, new-card order,
  timezone awareness, and any notes.

### Default assumptions

- Reviews happen at the user's `day_start_hour` unless `review_hour_local` is
  supplied. This only matters for steps that could cross a study-day boundary.
- Fuzzing is **off** so output is reproducible. Seeded fuzzing is a later phase.
- New cards are introduced in `(created_at, id)` order.
- Daily limits come from the preset; the request can override them through a
  `WhatIfScenario`.
- Card and deck retention overrides are honoured. A scenario retention overrides
  all of them.

## Retention: two answers

`compare_retentions` evaluates a grid (default `0.70 … 0.95` in `0.025` steps)
and returns both:

1. **Official optimum** — the retention that minimises study seconds per
   memorised card, matching `fsrs-rs`'s `optimal_retention`. It is computed only
   when the `SimulationEngine` is configured and `method` is `auto` or `optimal`;
   `grid` skips it. `auto` also skips it for decks where
   `deck_size * horizon > 200,000`, because the search is expensive.
2. **Budget recommendation** — the highest retention whose projected peak
   reviews/day and seconds/day fit the caller's `RetentionConstraint`.

If no point is feasible, the lowest-work point is returned with
`feasible=False`; the CLI exits `1` for a recommendation command in that case.

## CLI

The `fsrs-full` binary reads a versioned deck export. See
[deck export schema](#deck-export-schema).

```console
# 90-day projection, deterministic GOOD baseline
fsrs-full forecast --deck deck.json --horizon 90 --format json

# realistic seeded projection
fsrs-full forecast --deck deck.json --horizon 90 --ratings profile --seed 7

# compare retentions under a 30-minute daily budget
fsrs-full compare-retention --deck deck.json --horizon 365 \
  --retentions 0.80,0.85,0.90 --max-seconds-per-day 1800

# one recommendation
fsrs-full recommend-retention --deck deck.json --horizon 365 \
  --max-reviews-per-day 200

# named what-if scenarios
fsrs-full what-if --deck deck.json --scenarios scenarios.json --horizon 180
```

`scenarios.json`:

```json
{
  "scenarios": [
    {"label": "baseline"},
    {"label": "fewer-new", "new_per_day": 10},
    {"label": "shorter-max", "maximum_interval_days": 365},
    {"label": "one-step", "learning_steps": ["10m"]}
  ]
}
```

### Deck export schema (`schema_version: 1`)

```json
{
  "schema_version": 1,
  "user_id": "00000000-0000-0000-0000-000000000000",
  "now": "2026-10-30T09:00:00Z",
  "settings": {"timezone": "Europe/Berlin", "day_start_hour": 4},
  "presets": [
    {
      "id": "00000000-0000-0000-0000-000000001000",
      "name": "Default",
      "parameters": [21 floats],
      "desired_retention": 0.9,
      "learning_steps": ["1m", "10m"],
      "relearning_steps": ["10m"],
      "maximum_interval": 36500,
      "enable_fuzzing": false,
      "new_per_day": 20,
      "reviews_per_day": 200,
      "version": 0
    }
  ],
  "cards": [
    {
      "id": "00000000-0000-0000-0000-000000000101",
      "preset_id": "00000000-0000-0000-0000-000000001000",
      "state": "review",
      "step": null,
      "stability": 10.0,
      "difficulty": 5.0,
      "due": "2026-10-30T09:00:00Z",
      "last_review": "2026-10-20T09:00:00Z",
      "created_at": "2026-09-01T09:00:00Z",
      "updated_at": "2026-10-20T09:00:00Z",
      "reps": 5,
      "lapses": 0,
      "retention_override": null,
      "version": 0
    }
  ]
}
```

Rules:

- `schema_version` must be `1`.
- `presets` may be omitted; a default preset is created.
- `cards` may be omitted; the result is an empty deck.
- Omitted IDs become deterministic UUIDs. `preset_id` defaults to the first
  preset. `now` defaults to a fixed instant (`2026-01-01T09:00:00Z`) when the
  file and `--now` both omit it.
- Durations accept suffixed strings (`"1m"`, `"10h"`, `"1d"`) or seconds.
- `state` accepts `new|learning|review|relearning` or `0..3`. A NEW card gets
  `step: 0` automatically.

## Responsive calibration (deck snapshot + cache)

Measured on the development machine: **30,000 scheduler reviews replay in
~0.85 s (~28 µs/review)**; calendar arithmetic for the same volume adds ~0.38 s.
One more log costs ~28 µs. A full 30k rebuild is therefore ~1.5–2.5 s — fine
once, too slow for every slider tick. The intended product pipeline is:

1. Build an immutable `DeckSnapshot` once, off the UI thread, and cache it.
2. Precompute the retention grid in a background worker for that snapshot.
3. Use deterministic `expected_workload` to bracket the feasible region, then run
   full simulations only near the boundary.
4. Memoise by `(snapshot_id, parameters_hash, retention, limits, steps, profile,
   seed, horizon)`.
5. Debounce slider changes (~150 ms) and cancel stale runs with a generation
   counter.
6. On a new review, update the cached card in place and invalidate lazily; never
   replay the whole history.
7. Never run `optimal_retention` on the interactive path: it has no cancellation
   and can take seconds. Reserve it for an explicit "find optimum" action.

Target: cached slider paint < 16 ms; first curve 1–3 s in the background; refined
selected point < ~300 ms.

What `fsrs-full` provides today is the load-once deck snapshot
(`fsrs_core.cli.deck.Deck` / the in-memory store) and the fast upstream grid.
The background worker, debounce, generation counter and cache invalidation belong
to the consuming application, which owns the UI and the database; keeping them
there avoids a hidden mutable cache inside a library. The `ForecastService` is
stateless and safe to call concurrently from such a worker.

## Synthetic histories

`ForecastService.generate_history` builds a deterministic synthetic deck and
runs the same schedule engine over it, producing event-level review logs. It is
useful for optimizer validation, regression corpora and demos; nothing is
persisted.

```python
from fsrs_core.domain.simulation import SyntheticHistoryRequest

history = service.generate_history(
    SyntheticHistoryRequest(
        card_count=500,
        horizon_days=365,
        seed=42,
        ratings="profile",
        starting_state="mixed",
    )
)
print(history.card_count, history.review_count, history.long_term_review_count)
```

The CLI writes the existing optimizer export schema, so the output can be fed
straight into `fsrs-full optimize`:

```console
$ fsrs-full synthetic-history --cards 500 --horizon 365 --seed 42 \
    --format jsonl --output history.jsonl
$ fsrs-full optimize --logs history.jsonl

# also write a deck export for forecasts
$ fsrs-full synthetic-history --cards 500 --horizon 365 \
    --cards-output deck.json --format jsonl --output history.jsonl

# fail with exit code 1 unless the history can train the optimizer
$ fsrs-full synthetic-history --cards 30 --horizon 60 --validate-optimizer
```

`starting_state=mixed` creates half NEW cards and half REVIEW cards with seeded
stability, difficulty and due dates. `ratings=good` is a deterministic
best-case history; `ratings=profile` samples realistic outcomes. The same seed
and request always produce the same deck, logs and timestamps.

## Future: `srs-simulator`

https://github.com/open-spaced-repetition/srs-simulator is a research simulator
that decouples the memory model, behaviour model, cost model and scheduler; the
scheduler sees only a restricted card projection. It is **not vendored** and is
not a dependency. `SimulationEngine` is the swap-in port: a future
`SrsSimulatorEngine` adapter can replace the aggressive-upstream path without
changing `ForecastService` or the DTOs. See
`docs/plans/future/srs-simulator.md`.

## Parity and limits

- The schedule path is covered by unit tests for learning steps, daily limits,
  overdue backlog, study-day crossing, determinism and scenario comparison.
- `simulate` and `optimal_retention` are differentially tested against
  `fsrs-rs-python 0.9.3`, which bundles the same `fsrs 6.6.2`. The parity test is
  skipped when the installed native extension predates the simulation functions;
  rebuild with `uv run maturin develop`.
- `existing_cards`, `expected_workload` and `extract_simulator_config` have no
  Python reference in 0.9.3; those are covered by Rust unit tests and invariants.
- Upstream always samples from its learner profile. `ratings=good` applies only
  to the schedule path; the result notes say so.
- When several presets are in scope, the upstream path uses the first preset's
  parameter vector. The schedule path resolves parameters per card.
- `introduced_per_day` is cumulative and includes cards that already existed at
  the start. `new_introduced_per_day` is the corrected per-day count.
