# CHANGE-02 — Planning math primitives for FSRS Helper-style policy

- **Status / date:** verified, 2026-11-10.
- **Class:** E + X. Additive public API plus three new native functions. The
  existing scheduler, optimizer and simulation math is untouched, but the native
  ABI and parity surface grow, so the full parity gate applies.
- **Objective:** expose the pure FSRS math that FSRS Helper-style scheduling
  policy needs — `next_interval`, `retrievability_at` and `fuzz_bounds` — so the
  consuming app can implement Load Balance, Easy Days, Reschedule, Advance/
  Postpone, Flatten, Schedule Break and sibling dispersion without importing
  `_native` or reimplementing FSRS-6 formulas.
- **Requirement IDs:** REQ-PLAN-001 … REQ-PLAN-006.
- **Rationale:** FSRS-6 defines the memory model, not workload policy. Anki keeps
  load balancing, easy days and rescheduling in its scheduler layer and exposes
  card state and host APIs to add-ons; FSRS Helper implements the policy in
  Python. `fsrs-full` ported the review surface but kept `next_interval`,
  `retrievability_at` and the FSRS Helper fuzz-range variant private. Those three
  pure primitives are the only library gap.
- **Dependencies:** `fsrs = "=6.6.2"` (unchanged); existing `SchedulerEngine`,
  `ReviewReplayer`, `EffectiveConfigResolver`; transcribed FSRS Helper formulas
  for parity tests.
- **Affected modules/interfaces:**
  - `crates/fsrs-full-core/src/params.rs` (`factor_for_decay`)
  - `crates/fsrs-full-core/src/memory.rs` (`next_interval_with_decay`,
    `retrievability_at`)
  - `crates/fsrs-full-core/src/fuzz.rs` (`fuzz_bounds`)
  - `crates/fsrs-full-py/src/lib.rs` (three new `#[pyfunction]`s)
  - `src/fsrs_core/_native.pyi`
  - `src/fsrs_core/ports/planning.py` (new), `ports/__init__.py`
  - `src/fsrs_core/adapters/fsrs/engine.py` (`RustFsrsEngine` methods)
  - `tests/unit/adapters/test_planning_math.py` (new)
  - `tests/architecture/test_planning_api.py` (new)
  - `tests/parity/reference_planning.py` (new),
    `tests/parity/test_planning_parity.py` (new)
  - `docs/architecture.md`, `docs/parity-report.md`, `AGENTS.md`,
    `docs/SDLC-GOVERNANCE.md`, `README.md`
- **In scope:**
  - `next_interval(stability, desired_retention, decay, maximum_interval)`;
  - `retrievability_at(stability, elapsed_days, decay)`;
  - `fuzz_bounds(interval_days, last_interval_days, maximum_interval)` matching
    FSRS Helper `utils.get_fuzz_range`;
  - `PlanningMath` protocol implemented by `RustFsrsEngine`/`PyFsrsEngine`;
  - bit-exact parity tests against transcribed FSRS Helper formulas.
- **Out of scope:**
  - weighted interval selection, seeded RNG, easy-day modifiers;
  - advance/postpone, flatten, schedule-break and sibling-dispersion algorithms;
  - due-date writes, audit rows, collection/deck/note data;
  - `MemoryStateService`; read-only replay remains the exported `ReviewReplayer`;
  - `fuzz_interval`/draw, `Card.decay`, `ReviewLog.decay`, schema or repository
    port changes.
- **Acceptance criteria:** A19–A21 in `AGENTS.md`; A1–A18 must not regress.
- **Tests:**
  - Rust unit tests in `memory.rs`, `fuzz.rs` and `params.rs`;
  - `tests/unit/adapters/test_planning_math.py`;
  - `tests/architecture/test_planning_api.py`;
  - `tests/parity/test_planning_parity.py` against the transcribed reference.
- **Verification commands:**
  ```console
  uv run maturin develop
  cargo test --workspace
  cargo clippy --workspace --all-targets -- -D warnings
  cargo fmt --all -- --check
  uv run pytest
  uv run mypy
  uv run ruff check .
  ```
- **Documentation updates:** README, AGENTS, architecture, SDLC governance,
  parity report, `_native.pyi`, this change record.
- **Evidence:** Rust workspace tests pass (11 CLI + 81 core + 3 ULP probe);
  `cargo clippy --workspace --all-targets -- -D warnings`, `cargo fmt --all --
  --check`, `ruff` and `mypy` are clean. `uv run maturin develop` installs
  0.3.0; the full Python suite exits 0 (526 collected, 1 skipped) and the three
  new test modules contribute 19 passing tests. Scheduler benchmark on the
  release build is 3.07x (A7 PASS, 200,000 calls, repeat 3).
- **Risks and limitations:** R-019 (transcribed reference, not imported); the
  `fuzz_bounds`/`fuzz_range` distinction and negative decay sign are pinned by
  tests and documented in `_native.pyi` and `AGENTS.md`.
- **Owner approval:** requested with this change.
- **Commit links:** to be filled by the commit that lands this record.
