# Future performance options

- **Status:** probable future work, not scheduled.
- **Date:** 2026-11-22.
- **Context:** CHANGE-03 implemented Tier 1 and Tier 2 of the review-path
  performance review (`docs/plans/changes/CHANGE-03.md`). Two options were
  deliberately deferred.

## 1. Columnar simulation output

**What:** replace the PyO3 simulation result's per-card Python `dict` list with
columnar lists, a compact tuple list, or an additive columnar native function.

**Why it may matter:** `simulate` with a large `existing_cards` collection builds
one Python dict per card (`crates/fsrs-full-py/src/lib.rs`, simulation result
conversion). At the 200,000-card cap that is a lot of small objects.

**Pros**

- lower allocation pressure and peak memory for very large decks;
- potentially faster result conversion for existing-card simulations;
- additive: the current dict-per-card path can remain for compatibility.

**Cons**

- simulation CPU is dominated by the upstream `fsrs 6.6.2` simulator, so the
  end-to-end gain may be small;
- adds native ABI/API surface and a second result shape to test and document;
- the schedule-accurate forecast already uses a different path.

**Trigger:** profile a large simulation and show that PyO3 result conversion is a
material share of wall time or memory.

## 2. Forecast day-boundary cache

**What:** cache `StudyDay -> (day_start, day_end)` for one forecast run and reuse
the already-known current study day when applying the due policy. `_run_schedule`
already computes `calendar.day_bounds(day)` per day; `apply_due_policy` recomputes
boundaries per event.

**Pros**

- medium gain for long forecasts with many events per day;
- no native ABI change;
- values are pure functions of the calendar and study day.

**Cons**

- DST gaps/overlaps and skipped dates are parity-sensitive;
- caching the wrong key could silently shift a due date;
- needs dedicated DST and non-hour-offset tests, plus a profile showing boundary
  work is material.

**Trigger:** forecast profiling shows repeated `astimezone`/boundary work is a
material share of forecast time.

## Decision

Neither option is part of CHANGE-03. Revisit only with a profile that identifies
the cost and with the parity gates intact. Do not add either speculatively.
