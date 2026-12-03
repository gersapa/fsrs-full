# fsrs-full

FSRS-6 **scheduling and parameter optimization, both implemented in Rust**, shipped
as one Python package.

```python
from fsrs_core.adapters.fsrs import PyFsrsEngine      # Rust scheduler
from fsrs_core.adapters.fsrs.optimizer import RustOptimizer   # Rust optimizer
```

The import package is still `fsrs_core`, so this is a drop-in replacement for
`fsrs-core`: change the dependency, change nothing else.

## Why it exists

The scheduler used to live in this package and the optimizer lived in the consumer
app. The core could therefore evolve without the optimizer, and did — the two drifted.
Putting them in one folder would not have fixed that. What fixes it is that **the
scheduling math and the optimization math live in the same Rust crate, in the same
repository, behind the same version number, and are tested by the same suite**.

## What it contains

- **The complete FSRS-6 algorithm in Rust** — initial stability/difficulty, difficulty
  update, short-term stability, forget and recall stability, retrievability, interval
  calculation, and the full card state machine (Learning → Review → Relearning, step
  advancement, graduation, lapses, fuzzing, validation).
- **The parameter optimizer in Rust**, pinned to `fsrs = 6.6.2` — the exact crate
  version bundled by `fsrs-rs-python 0.9.3` — with bit-identical output.
- **Workload forecasts, what-if scenarios, retention experiments and synthetic
  histories** — a schedule-accurate path through the real engine plus the official
  aggregate simulator, exposed through Python services and the `fsrs-full` CLI.
- **Planning math primitives for FSRS Helper-style policy** — `next_interval`,
  `retrievability_at`, `retrievability_at_seconds`, `fuzz_bounds` and read-only
  replay through `ReviewReplayer`.
  Weighted selection, easy days, advance/postpone, flatten, break and sibling
  dispersion remain application policy.
- **Python keeps what is not FSRS**: DTOs, study-day and timezone arithmetic, the due
  policy, services, ports, and persistence contracts. No `datetime`, timezone or UUID
  ever crosses into Rust.

## Install

```console
$ uv add fsrs-full          # or: pip install fsrs-full
```

From source (requires Rust 1.77+; the repository pins 1.97.0):

```console
$ uv sync --all-groups
$ uv run maturin develop            # development build
$ uv run maturin develop --release  # required before benchmarking
$ uv build                          # wheel + sdist in dist/
```

## Quick start

### Scheduling

```python
from datetime import UTC, datetime
from uuid import uuid4

from fsrs_core.adapters.fsrs import PyFsrsEngine
from fsrs_core.domain import Card, SchedulingPreset
from fsrs_core.kernel.enums import Rating
from fsrs_core.kernel.ids import UserId

now = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
user = UserId(uuid4())
preset = SchedulingPreset.default(user, now=now)
card = Card.new(user, preset.id, now)

engine = PyFsrsEngine()
for rating in Rating:
    outcome = engine.review(card, rating, now, 0, 0, preset.scheduler, fuzzing=False)
    print(rating.name, outcome.state_after.name, outcome.interval_days,
          round(outcome.stability_after, 4))
```

`fuzzing=False` makes the result reproducible; production runs fuzz inside Rust.

### Optimization

```python
from fsrs_core.adapters.fsrs.optimizer import RustOptimizer
from fsrs_core.kernel.errors import InsufficientReviewHistory

try:
    fit = RustOptimizer().optimize(review_logs, preset.scheduler.parameters)
except InsufficientReviewHistory as exc:      # fewer than 400 reviews, etc.
    print(exc)
else:
    print(fit.parameters, fit.review_count, fit.card_count, fit.duration_ms)
```

The result is **not applied**. Optimizing never writes a due date, never reschedules a
card and never persists a preset — it returns a 21-value vector and the caller decides
what to do with it. That is deliberate: fitting is a pure computation over history.

## Simulation and forecasting

Forecasts are read-only: they project reviews and study time without scheduling a
card, writing a log or changing a preset. The schedule-accurate path drives the real
`scheduler` day by day, so it honours learning steps, study days, DST and daily
limits. A seeded `profile` mode samples realistic outcomes; `good` mode is the fast
deterministic baseline. `--method upstream` runs the official `fsrs 6.6.2`
aggregate simulator, and `--method both` shows the two projections side by side
without ever averaging them.

```python
from fsrs_core.application import ForecastService
from fsrs_core.adapters.fsrs import PyFsrsEngine
from fsrs_core.domain.simulation import ForecastRequest, RetentionConstraint

service = ForecastService(uow_factory, PyFsrsEngine(), clock)
forecast = service.forecast(user_id, ForecastRequest(horizon_days=90))
print(forecast.mean_reviews_per_day, forecast.peak_reviews_per_day)

comparison = service.compare_retentions(
    user_id,
    retentions=(0.80, 0.85, 0.90),
    constraint=RetentionConstraint(max_seconds_per_day=30 * 60),
)
print(comparison.recommended.retention)
```

The command line takes a versioned deck export instead of a flat review log:

```console
$ fsrs-full forecast           --deck deck.json --horizon 90 --format json
$ fsrs-full forecast           --deck deck.json --ratings profile --seed 7
$ fsrs-full compare-retention  --deck deck.json --retentions 0.8,0.85,0.9
$ fsrs-full recommend-retention --deck deck.json --max-seconds-per-day 1800
$ fsrs-full what-if            --deck deck.json --scenarios scenarios.json
$ fsrs-full synthetic-history  --cards 500 --horizon 365 --output history.jsonl
```

Every result reports its `method` and `assumptions`; the schedule and aggregate
engines are never mixed. See [`docs/simulation.md`](docs/simulation.md) for the deck
schema, assumptions, the two retention views and the responsive-calibration design.

## Command line

Two front ends over the same Rust core: `fsrs-full` (installed with the wheel) and
`fsrs-full-cli` (standalone, `cargo build -p fsrs-full-cli --release`). Both read the
same JSONL export and produce the same parameters; neither persists a fit.

```console
$ fsrs-full optimize --logs reviews.jsonl
$ fsrs-full status   --logs reviews.jsonl
$ fsrs-full schedule --card card.json --rating 3 --elapsed-days 10 --config config.json
$ fsrs-full selfcheck
```

JSONL is one object per line:

```json
{"card_id": 7, "rating": 3, "review_time": "2026-01-01T09:00:00Z", "elapsed_study_days": 4}
```

`rating` is `1..4` (again … easy); `review_time` is ISO-8601 (naive is read as UTC);
`duration_ms` is optional.

| Exit code | Meaning |
|---|---|
| `0` | success (including `status` below 400 reviews — that is a state, not an error) |
| `1` | insufficient review history |
| `2` | invalid input |
| `3` | the native extension could not be loaded |
| `4` | `selfcheck` or `compare` found a mismatch |

`fsrs-full compare --logs FILE --against-reference` is a development tool: it replays
the export through `py-fsrs` and the Rust engine and reports any difference. It needs
the dev dependencies and is imported lazily.

## Migrating from `fsrs-core`

1. Point the dependency at `fsrs-full` instead of `fsrs-core`.
2. Nothing else. The import package name, module paths and 45 public symbols the
   consumer app uses are unchanged and covered by `tests/architecture/test_api_surface.py`.

Two things to check in the caller, because they are application code, not library code:

- **`fsrs_core.adapters.fsrs.engine.PyFsrsEngine` now IS the Rust engine.** The old
  `py-fsrs` implementation moved to `fsrs_core.adapters.fsrs.reference_engine` and is
  for parity tests only. The name `PyFsrsEngine` was kept so imports do not change.
- **Delete the app's own optimizer adapter.** If the consumer keeps a module that does
  `from fsrs_rs_python import FSRS, FSRSItem, FSRSReview`, swapping the dependency
  leaves two optimizers in the process and the original drift problem intact. Replace
  it with `fsrs_core.adapters.fsrs.optimizer.RustOptimizer`, which reproduces the same
  three error messages, the same 400/1,000 thresholds and the same due rule.

`py-fsrs` is a **dev dependency only** from this version onward. `import fsrs_core`
does not import it, and a test asserts that.

## Performance

Measured on an i7-1185G7, release build, 1,000,000 `review()` calls:

| | old adapter (`py-fsrs`) | `fsrs-full` | ratio |
|---|---|---|---|
| scheduler | 73.4 s | 23.4 s | **3.13×** |

The optimizer runs at **parity** with `fsrs-rs-python`, not faster, and that is
structural: both call the same `fsrs 6.6.2` training loop, so only the Python glue
around it can differ. What did improve is that it needs **no torch** and no separate
package. See `docs/parity-report.md` for the full measurements and their noise band.

The current review path also caches a prevalidated native scheduler handle. A
release run after that change measured about **5.3×** at 200,000 calls / repeat 3, up
from the 3.07× baseline above; the 1,000,000-call artifact is unchanged.

## Development

```console
$ uv sync --all-groups
$ uv run maturin develop --release      # --release: benchmarks measure this build
$ uv run pytest                         # 530 tests (1 skipped)
$ uv run mypy
$ uv run ruff check
$ cargo test --workspace
$ cargo clippy --workspace --all-targets -- -D warnings
```

Parity suites are the contract and must never be weakened:

```console
$ uv run pytest tests/parity -v                      # scheduler, optimizer, adversarial
$ uv run python benchmarks/bench_scheduler.py
$ uv run python benchmarks/bench_optimizer.py --repeat 25
$ uv run python scripts/check_a10.py                 # reference repos untouched
```

The committed CI workflow runs the same gate on Ubuntu, Windows, and macOS, plus a
parity job that regenerates the reference corpus. Process, gates, and release policy
are in [`docs/SDLC-GOVERNANCE.md`](docs/SDLC-GOVERNANCE.md).

## Package layout

```text
crates/
  fsrs-full-core/   all FSRS-6 math: params, memory, scheduler, fuzz, optimizer, policy
  fsrs-full-py/     PyO3 bindings -> fsrs_core._native
  fsrs-full-cli/    standalone batch binary
src/fsrs_core/
  kernel/           IDs, enums, StudyDay, StudyCalendar, Clock, errors, defaults
  domain/           Card, ReviewLog, SchedulingPreset, UserSettings, optimizer/simulation DTOs
  ports/            SchedulerEngine, ParameterOptimizer, repositories, UnitOfWork
  application/      effective config, due/queue policy, services, replay, forecast service
  adapters/fsrs/    Rust engine + optimizer, py-fsrs mapping, reference engine (dev only)
  adapters/memory/  dict-backed store for tests
  testing/          reusable repository contract suite
  cli/              fsrs-full entry point, demo, deck loader, compare, selfcheck
```

## Docs

- [`docs/architecture.md`](docs/architecture.md) — layering, the Rust/Python boundary,
  the parity contract, study-day semantics, review and queue flow.
- [`docs/optimization.md`](docs/optimization.md) — thresholds, the due rule, item
  construction, and why optimization never touches your cards.
- [`docs/simulation.md`](docs/simulation.md) — workload forecasts, what-if scenarios,
  retention experiments, the deck export schema and the future `srs-simulator` note.
- [`docs/parity-report.md`](docs/parity-report.md) — what was verified against what,
  with the benchmark methodology.
- [`docs/plans/future/performance-optional.md`](docs/plans/future/performance-optional.md)
  — deferred performance options with pros, cons and trigger conditions.
- [`docs/plans/future/fsrs-rs-v5.2.0-gap.md`](docs/plans/future/fsrs-rs-v5.2.0-gap.md)
  — upstream capability inventory: what `fsrs-rs` v5.2.0 has that `fsrs-full`
  does not, and what is delegated or reduced.
- [`docs/db-contract.md`](docs/db-contract.md) — what a persistent store must implement.
- [`docs/SDLC-GOVERNANCE.md`](docs/SDLC-GOVERNANCE.md) — process authority: change
  classes, quality gates, parity rules, risk register, and release policy.

## Licence

MIT, preserved from [`fsrs-core`](https://github.com/open-spaced-repetition/fsrs-core).
