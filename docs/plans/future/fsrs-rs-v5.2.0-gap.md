# fsrs-rs v5.2.0 capability gap inventory

- **Status:** reference inventory, not a priority list. Updated 2026-12-03.
- **Basis:** public surface of `open-spaced-repetition/fsrs-rs` tag `v5.2.0`
  (`Cargo.toml` version `5.2.0`; `src/lib.rs` re-exports; `impl FSRS` in
  `src/inference.rs`; `src/model.rs`, `src/training.rs`, `src/simulation.rs`,
  `src/dataset.rs`) compared with `fsrs-full` 0.4.1 (`docs/plans/api-surface.json`,
  `crates/fsrs-full-core/src/lib.rs`, `src/fsrs_core/_native.pyi`, and the Python
  ports).
- **Use:** `[x]` present or equivalent; `[~]` present through delegation or with
  a reduced surface; `[ ]` absent from `fsrs-full`. An absence is not a defect
  unless a consumer needs it.
- **Related:** `CHANGE-05` closed the seconds-retrievability gap. See
  `docs/plans/changes/CHANGE-05.md`.

## 1. Retrievability

- [x] `current_retrievability(state, days_elapsed: u32, decay: f32)` — equivalent
  day-resolution math in `memory::retrievability` and
  `memory::retrievability_at`.
- [x] `current_retrievability_seconds(state, seconds_elapsed: u32, decay: f32)` —
  `memory::retrievability_seconds` and `memory::retrievability_at_seconds`,
  exposed through `_native` (CHANGE-05) and through
  `PlanningMath.retrievability_at_seconds` (CHANGE-06), so consumers do not
  import the native module. Raw elapsed seconds divided by 86,400; `f64`
  rather than upstream's `f32`.

## 2. Absent from fsrs-full

### Inference and evaluation

- [ ] `FSRS::memory_state_batch`
- [ ] `FSRS::historical_memory_states`
- [ ] `FSRS::memory_state_from_sm2`
- [ ] `FSRS::evaluate` and `ModelEvaluation` (log loss, RMSE bins)
- [ ] `FSRS::evaluate_with_time_series_splits`
- [ ] `FSRS::universal_metrics`
- [ ] `FSRS::benchmark`
- [ ] `FSRS::new_with_backend` / Burn backend selection
- [ ] `NextStates` as a Rust type; `NativeScheduler.preview` is a partial
  Python-only analogue

### Dataset and training helpers

- [ ] `filter_outlier`
- [ ] `prepare_training_data`
- [ ] `FSRSItem::long_term_review_cnt`
- [ ] Public `ItemProgress`, `CombinedProgressState`, `TimeSeriesSplit`,
  `Model`, `ModelConfig` types
- [ ] Simulation hook newtypes `CMRRTargetFn`, `PostSchedulingFn`,
  `ReviewPriorityFn`
- [ ] Upstream's `Parameters` slice alias is not re-exported upstream either;
  `fsrs-full` uses its own `SchedulerParams`

## 3. Delegated to `fsrs = 6.6.2` (not implemented locally)

These exist functionally through the pinned dependency, but their algorithms
are not maintained in this repository. Do not describe them as local
implementations.

- [~] Optimizer/training pipeline: Adam + BCE, time-series splits, batch
  shuffling, parameter clipping, parameter initialization, cosine-annealing
  learning rate, outlier filtering
- [~] `FSRSItem` / `FSRSReview` dataset types and optimizer item construction
  (`crates/fsrs-full-core/src/optimizer.rs`)
- [~] Simulation core, workload estimation and optimal retention
  (`crates/fsrs-full-core/src/simulation.rs`)
- [~] FSRS-6 model internals used by the external optimizer; `fsrs-full` owns
  its own scheduler formulas in `memory.rs`

## 4. Partial or reduced equivalents

- [~] `next_states` → `NativeScheduler.preview` returns rating rows; there is no
  Rust `NextStates` type or batch API.
- [~] `next_interval` → `fsrs-full` takes explicit `stability`,
  `desired_retention`, negative `decay` and `maximum_interval`, and returns whole
  days; upstream takes `rating` and returns `f32` days.
- [~] `optimal_retention` → Brent search over a reduced profile/limits surface;
  no progress callback, CMRR target function or upstream hook set.
- [~] `expected_workload` / `expected_workload_with_existing_cards` →
  `simulation::expected_workload_seconds` (PyO3 `expected_workload`) handles both
  empty and existing-card inputs internally; it is a dynamic-programming
  estimate, not the full upstream simulation surface.
- [~] `extract_simulator_config` → `extract_profile` (PyO3
  `extract_simulator_config`) calibrates a learner profile from revlogs.
- [~] `memory_state` → replay through the scheduler/`ReviewReplayer`; there is no
  standalone "replay this `FSRSItem`" entry point.
- [~] Errors → `FsrsError` with `kind()` rather than upstream's Snafu
  `FSRSError` variants.

## 5. fsrs-full-only surface (not gaps)

- Learning/relearning state machine, step advancement and graduation
- Interval fuzzing and fuzz-range computation
- Study-calendar and engine-day semantics owned by Python
- Presets, retention overrides and effective-config resolution
- Ports, application services, persistence contracts and `UnitOfWork`
- CLI (`fsrs-full`, `fsrs-full-cli`), deck loader, forecasts and self-check
- Optimizer due policy (400/1,000 review thresholds and the 30-day rule)
- Python packaging (`abi3-py311`, maturin) and the consumer-facing API surface

## 6. Architecture differences

- `fsrs-rs` v5.2.0 evaluates the curve in `f32`, is Burn-backed and ships **no
  Python bindings**; Python bindings live in the separate `fsrs-rs-python`
  package, which is only a dev parity reference here.
- `fsrs-full` is `f64`, bit-exact to `py-fsrs` 6.3.2 for the scheduler, and
  supports one native backend. Comparisons with `fsrs-rs` are therefore semantic
  unless a test deliberately quantizes to `f32`.
- Upstream exposes `FSRS` as the single inference object; `fsrs-full` exposes
  free functions in the Rust core plus `NativeScheduler` and module functions at
  the PyO3 boundary.

## 7. Refresh procedure

Run this when the pinned `fsrs` crate, the `fsrs-rs` parity reference, or the
`fsrs-rs-python` parity target changes, and during release audits.

1. Fetch the upstream `Cargo.toml` and `src/lib.rs` at the target tag; list the
   re-exports.
2. List every public method in `impl FSRS` at `src/inference.rs`, plus
   `src/training.rs`, `src/simulation.rs` and `src/dataset.rs` public items.
3. Compare against `crates/fsrs-full-core/src/lib.rs`,
   `src/fsrs_core/_native.pyi` and the Python ports. Mark delegated behavior
   `[~]`, not `[x]`.
4. Update this file and add or amend a `docs/plans/changes/CHANGE-NN.md` record.
   Do not silently drop an item because it is not currently needed.
