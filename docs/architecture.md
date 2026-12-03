# Architecture

## Purpose

`fsrs-full` is the scheduling and optimization core of a larger study application.
It implements **FSRS-6** (21 parameters) entirely in Rust — both the scheduler and
the parameter optimizer — and ships as one Python package with one test suite.

Around the algorithm it provides the concerns the algorithm itself does not cover:

- study-day semantics (timezone, configurable day start, DST);
- Anki-style scheduling presets (parameters, retention, steps, limits);
- per-card and per-deck desired-retention overrides;
- persistence ports, application services, and a DB contract.

It contains no database, HTTP or UI code.

## Layering

```text
crates/fsrs-full-core/        pure Rust: params, memory, scheduler, fuzz,
                              optimizer, policy, review. No PyO3, no datetime.
        ↓  (PyO3, module fsrs_core._native)
adapters/fsrs/                RustFsrsEngine, RustOptimizer, py-fsrs mapping
        ↑
application/                  EffectiveConfigResolver, due/queue policies,
                              Review/Queue/Stats/Forecast services, replay,
                              OptimizerService, shared elapsed-day rule
        ↑
ports/                        SchedulerEngine, ParameterOptimizer, repositories, UnitOfWork
        ↑
domain/                       Card, ReviewLog, SchedulingPreset, UserSettings,
                              EffectiveConfig, optimizer and simulation DTOs
        ↑
kernel/                       IDs, enums, StudyDay, StudyCalendar, Clock,
                              errors, FSRS-6 defaults
```

`kernel` and `domain` use only the standard library. `application` depends on
`ports` and never on `adapters`. Only `adapters/fsrs` imports `fsrs_core._native` or
`fsrs` (py-fsrs). `tests/architecture/test_import_boundaries.py` enforces all of this
with an AST scan plus fresh-interpreter `sys.modules` checks.

## The Rust/Python boundary

This is the most important design decision in the package. All FSRS logic is Rust;
what stays in Python is calendar bookkeeping and service orchestration, which is not
FSRS.

### Rust owns

- Every FSRS-6 formula: initial stability, initial difficulty, next difficulty,
  short-term stability, forget stability, recall stability, retrievability, next
  interval.
- The complete card state machine: Learning → Review, Review → Relearning,
  Relearning → Review, step advancement, graduation, lapse entry, and the
  "step beyond current steps" edge cases.
- Interval fuzzing and the fuzz range computation.
- Configuration validation (parameter bounds, retention range, step positivity,
  maximum interval).
- The optimizer: item construction, `compute_parameters`, review-count thresholds,
  and the "optimization is due" policy.
- A Rust CLI for batch operation.

### Python keeps

- `Card`, `ReviewLog`, `SchedulerConfig`, `SchedulingPreset`, `UserSettings` and all
  DTOs.
- `StudyCalendar` / `StudyDay` (timezone + DST + day-start-hour arithmetic).
- `apply_due_policy`.
- `ReviewService`, `QueueService`, `StatsService`, `ReviewReplayer`, ports, in-memory
  store.
- `parameters_hash` (formats floats with Python's `%.17g`).

### Why the boundary sits exactly there

The `SchedulerEngine` port already said:

> *"Elapsed counts are passed in, never re-derived inside the engine. This keeps the
> study-day policy in one place and makes a future engine swap possible."*

That is precisely the correct Rust boundary. The native engine receives
`(state, step, stability, difficulty, rating, elapsed_engine_days, config)` — plain
primitives — and returns `(state, step, stability, difficulty, interval_micros)`.
**No timezone, no `datetime`, no UUID, no database ever crosses into Rust.**

Consequences:

- No `chrono-tz` in the wheel — a whole class of DST bugs is structurally impossible.
- The Rust engine is a pure function, so it is trivially testable and fuzzable.
- `fsrs_cards` imports are unchanged.
- The port remains the seam for any future change.

## The parity contract

Anything not listed as tolerated is **exact equality**. The full rules, the fifteen
traps and the formulas are in the parity report and in the test suites; the short
version:

| Field | Rule |
|---|---|
| `state_after`, `step_after` | exact (`None` vs some value matters) |
| `interval_days`, `interval_seconds` | exact integer |
| `due_raw` | exact `datetime`, to the microsecond |
| `stability_after`, `difficulty_after`, `retrievability` | **exact f64 bit pattern**, compared with `struct.pack("<d", x)` — never a tolerance |
| optimized parameters | **bit-identical f32 vectors**, compared with `struct.pack("<f", x)` |

The five things that actually bite a reimplementation:

1. **`round()` is round-half-to-even.** Rust `f64::round_ties_even()`, never `round()`
   and never an `as i64` cast.
2. **`timedelta * float` rounds to the nearest microsecond, ties to even.** Do the
   arithmetic in integer microseconds.
3. **`timedelta.days` floors**, so use `div_euclid`, not truncation.
4. **`math.e ** x` is `E.powf(x)`, not `.exp()`.** A ulp probe covers `x ∈ [-50, 50]`
   at `1e-3` steps and asserts a zero difference; it runs on every `cargo test`.
5. **f64 and f32 must not be unified.** The scheduler is f64 (it mirrors `py-fsrs`);
   the optimizer is f32 (it mirrors `fsrs-rs-python`). Widen f32 → f64 only when
   returning parameters to Python, which is lossless.

### Quirks reproduced on purpose

Parity means "identical to what the consumer runs today", including its bugs. Three
are pinned by tests rather than fixed:

- **Fuzzing can overshoot its own upper bound by one day.** `py-fsrs` rounds
  `draw * (hi - lo + 1) + lo` and clamps to `maximum_interval`, not to `hi`.
- **The optimizer returns its starting vector on small corpora.** `fsrs 6.6.2`
  filters `(card, interval)` outliers before training and gives up when too little
  survives, so a corpus of a few hundred reviews can legitimately produce no change.
- **`initial_difficulty(Again)` clamps to ≈ 6.4133**, not to 10.0.

## Domain model

### SchedulingPreset

The Anki-style unit of configuration. It owns:

- the 21 FSRS weights;
- desired retention;
- learning and relearning steps;
- maximum interval and the fuzz flag;
- daily new/review limits.

Cards reference a preset by `preset_id`. Several cards share one preset. Updates
bump the preset version and affect future reviews only; review logs keep the preset
version and parameter hash used at review time.

### Card

Per-card memory state: `state`, `step`, `stability`, `difficulty`, `due`,
`last_review`, `reps`, `lapses`, `version`, plus `preset_id` and an optional
`retention_override`. The card does **not** store the FSRS parameters.

`State.NEW` is domain-only; inside the engine a new card is `Learning` with `step=0`
and no memory state.

### ReviewLog

An enriched, append-only record:

- identity: `id`, `user_id`, `card_id`, `preset_id`, `preset_version`, `sequence`;
- audit: `parameters_hash` (21 weights only), `effective_desired_retention`,
  `retention_source`;
- time: UTC `review_time`, `study_day`, IANA timezone, `day_start_hour`, offset,
  `elapsed_study_days`, `elapsed_engine_days`;
- state before/after (including `step_before`, required for replay);
- scheduling result: `scheduled_interval_days`, `scheduled_interval_seconds`,
  `duration_ms`.

`sequence` is the card's `reps` before the review; it gives a stable order for logs
that share a timestamp, and the optimizer sorts by `(review_time, id)`.

### UserSettings and EffectiveConfig

`UserSettings` holds the IANA timezone, `day_start_hour` (default 4), and an optional
default preset. It produces a `StudyCalendar`.

Desired retention resolves as:

```text
card.retention_override  >  deck/block override  >  preset default
```

`EffectiveConfigResolver` returns an `EffectiveConfig` containing a copy of the
preset's `SchedulerConfig` with the resolved retention and the `RetentionSource`.

Changing retention changes intervals only. Stability and difficulty updates do not
use desired retention, so per-card overrides cannot corrupt the memory model or the
parameter fitting.

## Study-day semantics

`StudyCalendar` converts a UTC instant to a local study day:

- convert to the user's IANA timezone;
- if the local hour is before `day_start_hour`, use the previous local date;
- otherwise use the local date.

`day_start` / `day_end` return UTC bounds. A boundary inside a DST gap resolves to the
**first real instant** at or after the requested wall time (e.g. 03:45 when the clock
jumps 02:45 → 03:45); ambiguous fall-back times use `fold=0`. A 23 h or 25 h local day
is still exactly one study-day step.

`elapsed_study_days` is the difference of study-day labels, clamped at 0 (a westward
timezone change can otherwise produce a negative delta).

### Learning grace

For `LEARNING` / `RELEARNING`, if real elapsed time is below 24 hours, the engine
receives `elapsed_engine_days = 0` even if the study day changed. This stops a
10-minute learning step that crosses 04:00 from becoming a one-day long-term update.
For `REVIEW`, the engine receives the pure study-day delta.

Both counts are stored on every review log.

## Review flow

`ReviewService.submit` runs in one `UnitOfWork`:

1. optional idempotency check by client-supplied `review_log_id`; the key is scoped to
   the same card **and** rating, otherwise `DuplicateReview`;
2. load card, preset, settings;
3. reject a review earlier than `card.last_review` with `InvalidReviewTime`;
4. optional optimistic-version check;
5. resolve effective config;
6. compute study and engine elapsed days;
7. atomically claim a daily slot for NEW/REVIEW, keyed by the **stored** `study_day`
   (learning steps bypass);
8. call `SchedulerEngine.review`;
9. apply the due policy;
10. save the card with compare-and-set and append the review log;
11. commit. Any error rolls back.

The due policy for a `REVIEW` outcome:

```text
target_day = study_day(review) + interval_days
due = clamp(raw_due, day_start(target_day), day_end(target_day) - 1µs)
assert study_day(due) == target_day
```

This fixes whole-24-hour due arithmetic on 25-hour fall-back days and spring-forward
days, where a raw due can land outside the target day in either direction.
Learning/relearning keep their exact minute-level due, even across the boundary.

`preview` is read-only and unfuzzed. `reschedule`:

- is a **no-op** when the preset version and effective retention are unchanged since
  the last review, so fuzzed due dates do not move;
- otherwise replays the logs under the current configuration, skipping strict pre-state
  verification when any log was produced by an older preset version;
- uses a **deterministic unfuzzed** due. It never calls `py-fsrs`'s `reschedule_card`.

`preset_version` and `parameters_hash` are audit and optimizer-grouping fields; the
full historical parameter vector is not stored, so replay always uses the current
preset configuration.

## The native engine adapter

`RustFsrsEngine` (aliased `PyFsrsEngine` for import compatibility) is the only
implementation of `SchedulerEngine`. It:

- converts `timedelta` steps to integer microseconds once, then calls
  `_native.review(...)` with plain primitives;
- maps domain states to engine states (`NEW` → `Learning`, step 0, no memory);
- builds `due_raw = at + timedelta(microseconds=interval_micros)` and floors to whole
  seconds, forcing `interval_days = 0` for any non-`REVIEW` outcome;
- forces fuzzing off for `preview` and `retrievability`;
- maps `ValueError` from validation to `InvalidSchedulerConfig`, and other engine
  failures to `SchedulerEngineError`.

The previous `py-fsrs` implementation now lives in
`adapters/fsrs/reference_engine.py` as `ReferencePyFsrsEngine`. It is used only by
parity tests and by the corpus generator, which must keep producing reference data
with the implementation that generated it.

## Persistence

The DB module is a separate repository. It implements:

- `CardRepository`, `ReviewLogRepository`, `PresetRepository`, `UserSettingsRepository`;
- `UnitOfWork` / `UnitOfWorkFactory`;
- the atomic operations `save(expected_version)` and `claim_daily_slot`.

`fsrs_core.testing.contracts.run_store_contract(harness)` is the reusable acceptance
suite. See `docs/db-contract.md`.

The in-memory adapters serialize write transactions with one re-entrant lock. They are
for tests and the CLI demo, not for production.

## Module responsibilities

| Module | Responsibility |
|---|---|
| `crates/fsrs-full-core/params.rs` | bounds table, validation messages, decay/factor |
| `.../memory.rs` | every FSRS-6 formula |
| `.../scheduler.rs` | the card state machine, one function per state |
| `.../fuzz.rs` | fuzz range and draw |
| `.../optimizer.rs` | item construction and `fsrs::compute_parameters` |
| `.../policy.rs` | 400/1,000 thresholds and the due rule |
| `.../simulation.rs` | guarded wrapper over `fsrs::simulate`, workload and `optimal_retention` |
| `crates/fsrs-full-py` | PyO3 surface `fsrs_core._native` (16 functions + `NativeScheduler`) |
| `crates/fsrs-full-cli` | batch `optimize` / `status` without Python |
| `kernel/` | IDs, enums, study calendar, clock, errors, FSRS-6 defaults |
| `domain/` | entities, presets, settings, DTOs, optimizer and simulation DTOs |
| `ports/` | `SchedulerEngine`, `PlanningMath`, `ParameterOptimizer`, `SimulationEngine`, repositories, `UnitOfWork` |
| `application/` | effective config, due/queue policy, services, replay, `OptimizerService`, `SimulationService`, `ForecastService`, shared `elapsed_days` |
| `adapters/fsrs/` | the native engine, optimizer and simulator, py-fsrs mapping, reference engine |
| `adapters/memory/` | dict-backed store for tests |
| `testing/` | reusable repository contract suite |
| `cli/` | `fsrs-full` entry point, demo, deck loader, forecasts, `compare`, `selfcheck` |

Simulation is read-only. `ForecastService` loads cards through the existing
paginated repository ports, never calls a write method, and adds no persistence
query. `docs/simulation.md` documents the assumptions, the deck schema and the
two-engine split.

### Planning math primitives

FSRS Helper-style scheduling needs three pure FSRS primitives that the review
path never had to expose:

| Primitive | Contract |
|---|---|
| `next_interval(stability, desired_retention, decay, maximum_interval)` | half-to-even rounding, one-day floor, maximum cap |
| `retrievability_at(stability, elapsed_days, decay)` | the forgetting curve for an explicit negative decay (`-w[20]`) |
| `retrievability_at_seconds(stability, seconds_elapsed, decay)` | the same curve at raw elapsed seconds; fractional days are `seconds_elapsed / 86_400`, and exact day multiples equal `retrievability_at` bit for bit |
| `fuzz_bounds(interval_days, last_interval_days, maximum_interval)` | FSRS Helper `get_fuzz_range`; not py-fsrs `fuzz_range` |

The raw-elapsed-seconds variants mirror what `fsrs-rs` v5.2.0 exposes as
`current_retrievability_seconds`. At the native boundary they are
`NativeScheduler.retrievability_seconds`, the module-level
`retrievability_seconds(weights, desired_retention, stability, seconds_elapsed)`
and `retrievability_at_seconds(stability, seconds_elapsed, decay)`. The planning
port exposes `PlanningMath.retrievability_at_seconds`, so consumers never import
`fsrs_core._native`. They divide `seconds_elapsed` by `86_400.0` and use the
same FSRS-6 curve. This is raw wall-clock elapsed time, not
`elapsed_engine_days`: the study-calendar clamp stays in Python and the
scheduling path does not use these functions. At exact day multiples they match
the day-based APIs bit-for-bit.

`PlanningMath` (`ports/planning.py`) is the pure port; `RustFsrsEngine` implements
it beside `SchedulerEngine` without widening the scheduler protocol. The engine
also caches a prevalidated native `NativeScheduler` per configuration, so the
review path does not re-extract weights or rebuild step vectors on every call.
Read-only replay is already provided by `ReviewReplayer`, which returns a rebuilt
`Card` without saving or committing.

Planning **policy** is not part of this package: weighted interval selection,
seeded RNG, easy days, advance/postpone, flatten, schedule break, sibling
dispersion, due-date writes and audit rows belong to the consuming application.
`fsrs-full` never owns a collection, deck or note.

## Upstream sync

Two upstreams can move, and each has a different gate.

**Bumping the `fsrs` crate** (the optimizer). Change the exact pin in
`crates/fsrs-full-core/Cargo.toml`, then:

1. `cargo tree -p fsrs-full-core -i fsrs` must show a single version.
2. `uv run pytest tests/parity/test_optimizer_parity.py` — bit-identity is the gate.
3. `uv run python benchmarks/bench_optimizer.py --repeat 25` — the ratio will move
   with a new training loop. Do not read a change here as a regression in this
   package; both sides share the loop.

**Bumping the `py-fsrs` reference** (the scheduler). The scheduler is a *port*, not a
dependency, so a new `py-fsrs` version means re-deriving behaviour, not swapping a
version number:

1. Diff `py-fsrs`'s `scheduler.py` against the version the port was written from
   (6.3.2). Any change to a formula, a rounding call or a branch is a port change.
2. Regenerate the golden corpus with `--write-golden`, using
   `ReferencePyFsrsEngine` so the fixture keeps being produced by the reference.
3. `uv run pytest tests/parity -v` — zero mismatches, no tolerance.
4. Re-run `tests/architecture/test_import_boundaries.py`: if `py-fsrs` gained an
   import, the firewall may now be wrong.

Never bump either upstream without a green parity run. The parity fixtures exist to
make an upstream change fail loudly rather than silently alter results.

## Future modules

| Module | Responsibility |
|---|---|
| **DB** | Schema, migrations, SQL/ORM, transactions; implements these ports |
| **Content** | Notes, decks as knowledge categories, tags, media, card creation, retention overrides |
| **Planning** | Priority, deadlines, urgency scores, block/deck/item hierarchy; planning **policy** uses the pure `PlanningMath` primitives |
| **Session** | Study flow, interleaving, queue-order randomization, undo/bury/suspend, cram |
| **articleSRS** | Sibling scheduler for articles/books/videos; shares only the kernel |
| **Importer** | CSV/Anki/other imports |
| **API/UI** | FastAPI or desktop/web UI |

Cross-module workflows (article → cards, priority → queue, deck override → resolver)
belong to the app/content/planning layers. This module never imports them. These
modules belong to the consuming application or to separate repositories; they are not
a roadmap for `fsrs-full`.

The pure FSRS math those modules need — interval, retrievability and fuzz bounds —
now lives here as `PlanningMath`. Only the policy layer stays outside; it consumes
these primitives and never reimplements the formulas.

Optimization used to be on this list. It now lives in `crates/fsrs-full-core`, which
is the point of the package.
