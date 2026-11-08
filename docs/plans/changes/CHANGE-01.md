# CHANGE-01 — Simulation, workload forecasting and retention experiments

- **Status / date:** verified, 2026-11-08.
- **Class:** E + X. Additive Python/CLI capability plus four new native functions;
  the existing scheduler and optimizer math is untouched, but the native ABI and
  parity surface grow, so the full parity gate applies.
- **Objective:** let users project future workload, compare retention choices,
  run what-if scenarios and generate synthetic review histories, without
  scheduling or persisting anything.
- **Requirement IDs:** REQ-SIM-001 … REQ-SIM-012.
- **Rationale:** the package could report observed statistics and static due
  dates, but not answer "what will next month cost if I choose this retention?"
  The two existing references solve different halves: the real engine knows
  learning steps, study days and daily limits; the upstream simulator is fast and
  provides the official efficiency optimum. The change exposes both, labelled and
  never averaged.
- **Dependencies:** `fsrs = "=6.6.2"` (unchanged); `fsrs-rs-python 0.9.3` for
  parity; existing `SchedulerEngine`, `EffectiveConfigResolver`, `StudyCalendar`,
  `apply_due_policy` and repository ports.
- **Affected modules/interfaces:**
  - `crates/fsrs-full-core/src/simulation.rs` (new), `error.rs`, `lib.rs`
  - `crates/fsrs-full-py/src/lib.rs` (four new `#[pyfunction]`s)
  - `src/fsrs_core/_native.pyi`
  - `src/fsrs_core/domain/simulation.py`, `domain/__init__.py`
  - `src/fsrs_core/ports/simulation.py`, `ports/__init__.py`
  - `src/fsrs_core/adapters/fsrs/simulation.py`, `adapters/fsrs/__init__.py`
  - `src/fsrs_core/application/forecast_service.py`, `simulation_service.py`,
    `elapsed.py`, `application/__init__.py`, `review_service.py`
  - `src/fsrs_core/cli/deck.py`, `cli/_parse.py`, `cli/main.py`
  - `docs/simulation.md`, `docs/architecture.md`, `docs/optimization.md`,
    `docs/db-contract.md`, `docs/parity-report.md`, `docs/plans/future/srs-simulator.md`
- **In scope:**
  - schedule-accurate forecast, what-if scenarios, retention grid and both
    recommendations (official optimum + workload budget);
  - seeded realistic (`profile`) and deterministic (`good`) outcome modes;
  - upstream `simulate`, `expected_workload*`, `optimal_retention` and
    `extract_simulator_config` wrappers with input guards;
  - deterministic synthetic decks and JSONL review histories accepted by
    `fsrs-full optimize`;
  - versioned deck export and the new CLI commands.
- **Out of scope:**
  - FSRS-7;
  - a PostgreSQL adapter (the DB repository owns it);
  - vendoring `srs-simulator`;
  - persisted forecast/retention caches and UI widgets (the consuming app owns
    the background worker and cache);
  - seeded fuzzing inside the schedule path (`fuzzing=False` for reproducibility).
- **Acceptance criteria:** A11–A18 in `AGENTS.md`.
- **Tests:**
  - Rust unit tests in `crates/fsrs-full-core/src/simulation.rs`;
  - `tests/unit/domain/test_simulation.py`, `tests/unit/application/test_elapsed.py`,
    `tests/unit/application/test_forecast.py`,
    `tests/unit/adapters/test_simulation_adapter.py`;
  - `tests/integration/test_cli_simulate.py`;
  - `tests/parity/test_simulation_parity.py` against `fsrs-rs-python 0.9.3`;
  - `tests/architecture/test_simulation_api.py`, import-boundary and API-surface tests.
- **Verification commands:**
  ```console
  uv run pytest
  uv run mypy
  uv run ruff check .
  cargo test --workspace
  cargo clippy --workspace --all-targets -- -D warnings
  cargo fmt --all -- --check
  ```
- **Documentation updates:** README, AGENTS, architecture, optimization,
  db-contract, parity report, new `docs/simulation.md`, and the future
  `srs-simulator` note.
- **Evidence:** full Python suite passes (one intentional golden-regeneration
  skip); 73 core + 11 CLI Rust tests pass; `simulate` and `optimal_retention` are
  bit-identical to `fsrs-rs-python 0.9.3` for the same config and seed;
  `mypy`, `ruff`, `clippy` and `rustfmt` are clean.
- **Risks and limitations:** R-015 … R-018 below; upstream has no timezone/DST or
  real step delays, uses the first preset's parameters when several are in scope,
  and `optimal_retention` is slow and non-cancellable.
- **Owner approval:** requested with this commit.
- **Commit links:** to be filled by the commit that lands this record.
