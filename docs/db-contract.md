# DB module contract

## Purpose and ownership

This document describes what a separate DB module must implement to persist
`fsrs_core` state. The DB module owns its schema, migrations, SQL/ORM, indexes,
connection management, and transaction semantics. The `fsrs_core` package owns
the port definitions, the domain entities, and the reusable contract test suite.

- Contract version: **1** (`CONTRACT_VERSION = 1` in the DB repo's own code).
- No SQL, ORM, or migration code lives in this repository.
- The DB module may serve other consumers (importer, articleSRS). Each consumer
  defines the narrow ports it needs; the DB module implements them and may
  expose one concrete `UnitOfWork` with additional repositories.

## Ports to implement

From `fsrs_core.ports.repositories`:

- `CardRepository`
- `ReviewLogRepository`
- `PresetRepository`
- `UserSettingsRepository`
- `DailySlotKind` (`NEW`, `REVIEW`)

From `fsrs_core.ports.unit_of_work`:

- `UnitOfWork` — `cards`, `review_logs`, `presets`, `settings`, `commit`,
  `rollback`, context manager.
- `UnitOfWorkFactory` — callable returning a UoW.

Every method is explicitly `user_id`-scoped. No query may return another user's
rows.

## Suggested schema

UUID primary keys are recommended; all timestamps are UTC. Names are suggestions,
not a frozen DDL.

### presets

| Column | Type | Notes |
|---|---|---|
| `preset_id` | uuid | PK |
| `user_id` | uuid | owner, indexed |
| `name` | text | non-empty |
| `parameters` | jsonb / double precision[21] | 21 FSRS weights |
| `desired_retention` | double precision | 0 < r < 1 |
| `learn_steps` | int[] / jsonb | seconds |
| `relearn_steps` | int[] / jsonb | seconds |
| `maximum_interval` | int | days |
| `enable_fuzzing` | bool | |
| `new_per_day` | int | |
| `reviews_per_day` | int | |
| `version` | bigint | optimistic lock, starts at 0 |
| `created_at`, `updated_at` | timestamptz | UTC |

### cards

| Column | Type | Notes |
|---|---|---|
| `card_id` | uuid | PK |
| `user_id` | uuid | owner |
| `preset_id` | uuid | FK, same user |
| `state` | smallint | 0 NEW, 1 LEARNING, 2 REVIEW, 3 RELEARNING |
| `step` | int null | |
| `stability` | double precision null | > 0 when set |
| `difficulty` | double precision null | 1..10 when set |
| `due` | timestamptz | UTC |
| `last_review` | timestamptz null | UTC |
| `created_at`, `updated_at` | timestamptz | UTC |
| `reps` | int | >= 0 |
| `lapses` | int | 0 <= lapses <= reps |
| `retention_override` | double precision null | 0 < r < 1 |
| `version` | bigint | optimistic lock |

### review_logs

Store every `ReviewLog` field. Important columns:

- `log_id` (uuid, PK), `user_id`, `card_id`, `preset_id`;
- `preset_version`, `sequence` (the card's `reps` before the review),
  `parameters_hash` (hash of the 21 weights only);
- `rating` (1..4), `review_time` (timestamptz), `created_at`;
- `study_day` (date), `timezone` (text), `day_start_hour`, `utc_offset_minutes`;
- `elapsed_study_days`, `elapsed_engine_days`;
- `effective_desired_retention`, `retention_source` (`card`/`deck`/`preset`);
- `state_before`, `step_before`, `stability_before`, `difficulty_before`;
- `state_after`, `step_after`, `stability_after`, `difficulty_after`;
- `scheduled_interval_days`, `scheduled_interval_seconds`, `duration_ms`.

Logs are append-only. A duplicate `log_id` raises `DuplicateReview`.

### user_settings

| Column | Type |
|---|---|
| `user_id` | uuid PK |
| `timezone` | text (IANA key) |
| `day_start_hour` | smallint (0..23) |
| `default_preset_id` | uuid null |
| `version` | bigint |

### user_day_counters (optional)

The DB may implement `claim_daily_slot` with a counter row keyed by
`(user_id, preset_id, kind, study_day)`, or with a serializable transaction /
advisory lock. The observable guarantee is what matters. Claims and counts are
keyed by the **stored** `study_day`, never by a window recomputed from the
user's current `day_start_hour`; changing that setting must not move historical
usage between days.

## Invariants

- `user_id` scoping on every read and write; cross-user reads return `None` or
  raise the documented not-found error.
- `card.preset_id` must belong to the same user; deleting a referenced preset
  raises `PresetInUse`.
- All persisted datetimes are UTC-aware; the DB never converts timezones.
- `Card.version` is monotonic. `save(expected_version)` performs a compare-and-set
  and returns the saved card with `version = expected + 1`; a mismatch raises
  `ConcurrencyConflict`. A new preset starts at version 0; only persistence
  increments it.
- `0 < retention_override < 1`; `0 < effective_desired_retention < 1`.
- `stability > 0`; `1 <= difficulty <= 10`; `0 <= lapses <= reps`; `version >= 0`.
- `step_before` is non-null for learning/relearning states and null for REVIEW.
  NEW logs must have null memory state; reviewed logs must have
  `stability_before`/`difficulty_before`.
- `sequence >= 0`; it is stable per card and should be unique for
  `(user_id, card_id, sequence)`.
- Review logs are immutable and unique by `log_id`.

## Query contracts

- `list_due_cards`: `due <= now`, ordered by `(due, card_id)`; optional `preset_id`;
  `after` cursor; `limit`.
- `list_new_cards`: `state = NEW`, ordered by `(created_at, card_id)`; optional
  `preset_id`; `after` cursor; `limit`.
- `count_due_cards`: due `<= now_utc` with the requested states/preset.
- `count_due_between`: `start_utc <= due < end_utc`, for workload forecasts.
- Daily counts: `count_new_introduced` (logs with `state_before = NEW`) and
  `count_reviews` (`state_before = REVIEW`) whose **stored** `study_day`
  equals the requested day.
- Stats aggregates filter by stored `study_day`, not by recomputed local dates.
- `list_for_user` and `list_for_card` return deterministic order by
  `(review_time, log_id)` and support cursors/limits.

## Concurrency and transactions

- One `UnitOfWork` is one transaction. Repositories are transaction-bound; no
  autocommit.
- `commit()` persists card + log atomically. `rollback()` or an exception leaves
  nothing behind.
- `claim_daily_slot` must be atomic: under concurrent submissions, exactly
  `limit` claims may succeed. A rollback must release the claim.
  - Counter row: atomic conditional `UPDATE ... SET count = count + 1 WHERE count < limit`.
  - Or serializable/advisory-lock transaction around the claim.
- `save(expected_version)` uses
  `UPDATE ... WHERE card_id = ? AND user_id = ? AND version = ?`; zero rows means
  `ConcurrencyConflict`.
- Duplicate `log_id` maps to `DuplicateReview`.

## Indexes

At minimum:

- `cards (user_id, preset_id, state, due, card_id)`
- `cards (user_id, preset_id, state, created_at, card_id)`
- `review_logs (user_id, card_id, review_time)`
- `review_logs (user_id, card_id, sequence)`, ideally unique
- `review_logs (user_id, preset_id, study_day, state_before)`
- `review_logs (user_id, preset_id, study_day, rating)`
- unique `review_logs (user_id, log_id)`
- `presets (user_id)`

## Time

The DB stores UTC `timestamptz` values and date labels. It never applies a
timezone or day-start policy. `fsrs_core` computes `study_day`, `day_start_hour`,
`elapsed_study_days`, and `elapsed_engine_days` in Python and stores them.

## Error mapping

Map storage exceptions to the domain errors in `fsrs_core.kernel.errors`:

- not found → `CardNotFound`, `PresetNotFound`, `SettingsNotFound`;
- version mismatch → `ConcurrencyConflict`;
- duplicate log → `DuplicateReview`;
- referenced preset deletion → `PresetInUse`;
- invalid input → `ValidationError`.

Do not leak SQL/ORM exception types through the ports.

## Contract tests

The DB repo should import `run_store_contract` and run it against a harness:

```python
from fsrs_core.testing.contracts import run_store_contract
from fsrs_core.testing.harness import StoreHarness


class SqlHarness(StoreHarness):
    def reset(self) -> None: ...       # truncate/reset schema
    def new_user(self) -> UserId: ...  # fresh user ID
    def uow(self) -> UnitOfWork: ...   # open a transaction


def test_store_contract() -> None:
    run_store_contract(SqlHarness())
```

The suite covers preset/settings/card CRUD, preset updates and version
increment, user isolation, cross-user preset rejection, optimistic locking,
rollback atomicity, due/new ordering, instant-range forecasts, daily-slot
claims keyed by stored study_day, duplicate logs, cursor/preset filters, every
review-log aggregate, preset deletion protection, and aggregate query scoping.
Add DB-specific tests for concurrent claims, SQL type round-trips, and
database-specific pagination behaviour.

## Contract versioning

Bump `CONTRACT_VERSION` in the DB repo when the port surface changes. Additive
changes (new optional methods) get a deprecation window; removing or changing a
method is a breaking change and requires a coordinated update in both repos.

## Out of scope

- Schema for the importer, content module, articleSRS, or planning module.
- Per-deck overrides: the content module owns deck rows and supplies the
  resolved deck retention to `EffectiveConfigResolver`.
- Cross-module transactions beyond sharing the concrete `UnitOfWork` object.
- Optimizer results: `fsrs_core` computes a 21-parameter vector and never
  persists it. Applying or storing a fit is the caller's responsibility. A
  shared optimizer-result store would be a new, separately versioned contract.
- Simulation and forecast state: `ForecastService` is read-only. It pages through
  the existing `list_due_cards` / `list_new_cards` queries and never calls a write
  method. Forecasts, scenario results and retention grids are derived values; if
  an application wants to cache them, that is its own store, not this contract.
