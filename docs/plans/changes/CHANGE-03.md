# CHANGE-03 — Review-path performance: cached config and native scheduler handle

- **Status / date:** verified, 2026-11-22.
- **Class:** E + X. Additive native `NativeScheduler` class plus Python/Rust
  performance changes. FSRS formulas and parity fixtures are unchanged, but the
  native ABI grows, so the full parity gate applies.
- **Objective:** remove repeated configuration validation, step conversion and
  PyO3 weight extraction from the review path, and reduce repeated work in
  forecast/replay/simulation, without changing any FSRS result.
- **Requirement IDs:** NFR-PERF-001 … NFR-PERF-008.
- **Rationale:** committed measurements showed the native review at about
  2.3 µs and `RustFsrsEngine` at about 12.9 µs, so the Python adapter — not the
  Rust math — dominated the Rust-side path. The optimizations target that gap.
- **Dependencies:** existing `SchedulerEngine`, `PlanningMath`, `ReviewReplayer`,
  `ForecastService`; `fsrs = "=6.6.2"` unchanged.
- **Affected modules/interfaces:**
  - `crates/fsrs-full-core/src/params.rs` — cached `decay`, `factor`,
    `initial_easy_difficulty`, `SchedulerParams::new`
  - `crates/fsrs-full-core/src/memory.rs` — use the cached values
  - `crates/fsrs-full-core/src/scheduler.rs` — `review_with_fuzzing`
  - `crates/fsrs-full-core/src/simulation.rs` — shared `Arc<Vec<f32>>`
  - `crates/fsrs-full-py/src/lib.rs` — `NativeScheduler` (`#[pyclass]`), batch
    `preview`, `run_review` helper
  - `src/fsrs_core/_native.pyi`
  - `src/fsrs_core/domain/config.py` — `with_retention` no-op
  - `src/fsrs_core/adapters/fsrs/engine.py` — cached handle, memoized steps,
    batch preview, handle retrievability
  - `src/fsrs_core/application/forecast_service.py` — one default profile per
    run, scheduler cache, single cost lookup
  - `src/fsrs_core/application/replay.py`,
    `src/fsrs_core/application/review_service.py` — ordered replay, cached
    calendar/resolver, no duplicate sort
  - `benchmarks/bench_scheduler.py` — release-size heuristic updated for the
    larger release extension
- **In scope (Tier 1 + Tier 2):**
  1. `SchedulerConfig.with_retention` returns `self` when unchanged.
  2. `_steps_us` is memoized and returns an immutable tuple.
  3. `SchedulerParams` caches `decay`, `factor` and the unclamped Easy initial
     difficulty.
  4. `NativeScheduler` prevalidates once; `RustFsrsEngine` caches it by identity
     and by value (bounded).
  5. Native batch `preview` for all four ratings.
  6. `ForecastService` constructs one default `SimulationProfile` per run,
     caches the resolved scheduler per preset/override/scenario, and performs
     one cost lookup per event.
  7. `ReviewReplayer` accepts `ordered=True`, caches calendars by
     `(timezone, day_start_hour)`, hoists the effective scheduler, and
     `ReviewService.reschedule` stops sorting twice.
  8. Simulation shares one `Arc<Vec<f32>>` of parameters across existing cards.
- **Deferred / probable future:**
  - columnar simulation output;
  - forecast day-boundary cache.
  Both are documented with pros, cons and trigger conditions in
  [`docs/plans/future/performance-optional.md`](../future/performance-optional.md).
- **Out of scope:**
  - any policy, due-date, schema or repository-port change;
  - changes to FSRS formulas, rounding or fuzz semantics.
- **Acceptance criteria:** A1–A21 must not regress; add A22 (native handle
  reuses validated params and preserves review/preview/retrievability results)
  and A23 (Tier 1/2 changes preserve parity and do not reduce the A7 ratio).
- **Tests:**
  - Rust unit tests for cached params, `review_with_fuzzing`, and simulation.
  - `test_engine.py` — preview equals four individual reviews; handle reuse by
    identity and value.
  - `test_domain.py` — `with_retention` identity.
  - Existing forecast/replay/service suites.
  - Full parity suite unchanged.
- **Verification commands:**
  ```console
  uv run maturin develop
  cargo test --workspace
  cargo clippy --workspace --all-targets -- -D warnings
  cargo fmt --all -- --check
  uv run pytest
  uv run mypy
  uv run ruff check .
  uv run maturin develop --release
  uv run python benchmarks/bench_scheduler.py --calls 200000 --repeat 3
  ```
- **Evidence:** Rust workspace tests pass; full Python suite exits 0
  (530 collected, 1 skipped); `ruff`, `mypy`, `clippy` and `rustfmt` clean.
  Release benchmark: 5.0–5.4x across runs (A7 PASS, 200,000 calls, repeat 3), up from the
  3.07x baseline. Cached engine review measures about 4.9 µs versus about
  1.2 µs for a bare native review; a fresh (uncached) config is slower and is
  not the common path after `with_retention` became a no-op.
- **Risks and limitations:** the handle caches require `SchedulerConfig` to be
  immutable (it is frozen) and bounded to eight value-keyed entries; the
  benchmark uses a module-level constant config, so the fresh-config path must
  be measured separately before making broader claims. Optional columnar
  simulation output and the forecast day-boundary cache are tracked as probable
  future work in
  [`docs/plans/future/performance-optional.md`](../future/performance-optional.md).
- **Owner approval:** requested with this change.
- **Commit links:** to be filled by the commit that lands this record.
