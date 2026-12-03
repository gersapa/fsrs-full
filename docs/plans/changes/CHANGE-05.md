# CHANGE-05 — Add seconds-resolution retrievability

- **Status / date:** verified, 2026-12-03. The native layer is built, installed
  in-tree and covered by the full suite. Port exposure for consumers moved to
  `CHANGE-06`.
- **Class:** E. Additive, backward-compatible Rust and native API. No FSRS
  formula, rounding rule, parity fixture, Python consumer surface
  (`docs/plans/api-surface.json`) or version change.
- **Objective:** expose raw-elapsed-seconds retrievability, matching the two
  retrievability entry points in `fsrs-rs` v5.2.0
  (`current_retrievability_seconds` alongside `current_retrievability`).
- **Requirement IDs:** REQ-NATIVE-001 (native ABI addition),
  REQ-PLAN-007 (seconds-resolution retrievability primitive).
- **Rationale:** verification against the upstream tag showed that `fsrs-rs`
  v5.2.0 provides whole-day and whole-second retrievability, while
  `fsrs-full` 0.4.1 provided only whole-day
  `retrievability`/`retrievability_at`. Consumers needing sub-day precision had
  to divide by 86,400 in Python, outside the boundary that owns this unit rule.
- **Dependencies:** existing `retrievability`, `retrievability_at`,
  `retrievability_with_factor`, `SchedulerParams::{decay, factor}`, and the
  PyO3 `day_count`/`require_positive_finite`/`require_decay` validation helpers.
  The Python study-calendar clamp remains unchanged and authoritative for
  `elapsed_engine_days`.
- **Affected modules/interfaces:**
  - `crates/fsrs-full-core/src/memory.rs` — fractional-day curve helper and two
    new public functions.
  - `crates/fsrs-full-py/src/lib.rs` — `NativeScheduler.retrievability_seconds`,
    module-level `retrievability_seconds` and `retrievability_at_seconds`.
  - `src/fsrs_core/_native.pyi` — stubs and the documented unit exception.
  - `tests/parity/test_planning_parity.py` — parity and validation coverage.
  - `docs/architecture.md`, `docs/parity-report.md` — design and evidence notes.
- **In scope:**
  1. `memory::retrievability_seconds(params, stability, seconds_elapsed: u32)`
     and `memory::retrievability_at_seconds(stability, seconds_elapsed: u32,
     decay)`, both using `seconds_elapsed / 86_400.0` fractional days.
  2. Generalize the private curve helper to take `elapsed_days: f64`; existing
     day callers pass `f64::from(u32)`, so their results stay bit-identical.
  3. Native wrappers accepting `i64` seconds and raising `ValueError` for
     negative or above-`u32::MAX` values via `day_count`.
  4. Tests for exact-day equality, fractional days, `None` stability, zero and
     `u32::MAX` boundaries, preset/decay equivalence, and validation errors.
- **Out of scope:**
  - `SchedulerEngine`/`PlanningMath` port methods and application services
    (port exposure is `CHANGE-06`);
  - study-calendar, timezone or engine-day rule changes;
  - any FSRS formula, interval, fuzz, state-machine or parity-fixture change;
  - an upstream `fsrs` crate bump;
  - a version bump or release artifact.
- **Acceptance criteria:**
  - at `seconds = days * 86_400`, both seconds functions are bit-for-bit equal
    to their day counterparts;
  - fractional elapsed seconds use fractional days and lie between the adjacent
    whole-day results;
  - `None` stability returns `0.0` for `retrievability_seconds`;
  - negative and `>= 2**32` seconds raise `ValueError`; invalid stability/decay
    raise `ValueError`;
  - existing Rust and Python suites do not regress.
- **Tests:**
  - Rust (`crates/fsrs-full-core/src/memory.rs`):
    `retrievability_seconds_at_whole_days_matches_the_day_api`,
    `retrievability_seconds_uses_fractional_days`,
    `retrievability_seconds_of_new_card_is_zero`,
    `retrievability_at_seconds_matches_the_preset_wrapper`,
    `retrievability_at_seconds_is_one_at_zero_elapsed`,
    `retrievability_seconds_accepts_u32_max`.
  - Python (`tests/parity/test_planning_parity.py`):
    `test_retrievability_seconds_at_whole_days_matches_day_api_bit_for_bit`,
    `test_retrievability_at_seconds_matches_fsrs_helper_bit_for_bit`,
    `test_native_scheduler_retrievability_seconds_matches_module_function`,
    `test_retrievability_seconds_rejects_negative_and_too_large`,
    `test_retrievability_at_seconds_rejects_invalid_scalars`.
- **Documentation updates:**
  - `docs/architecture.md` — native function count and seconds-resolution note.
  - `docs/parity-report.md` §11 — evidence and the f32/f64 caveat.
  - `docs/plans/future/fsrs-rs-v5.2.0-gap.md` — upstream capability inventory.
  - `README.md` Docs and `AGENTS.md` file map — navigation for the inventory.
- **Verification commands:**
  ```console
  cargo fmt --all
  cargo test -p fsrs-full-core
  cargo clippy --workspace --all-targets -- -D warnings
  uv run maturin develop
  uv run pytest tests/parity/test_planning_parity.py \
    tests/unit/adapters/test_engine.py tests/unit/adapters/test_planning_math.py -q
  uv run ruff check
  uv run mypy
  cargo test --workspace
  uv run pytest -q
  ```
- **Evidence (2026-12-03):**
  - `cargo test --workspace`: 101 passed, 0 failed (11 CLI, 87 core, 3 ulp probe).
  - `cargo clippy --workspace --all-targets -- -D warnings`: clean.
  - `uv run ruff check`: all checks passed.
  - `uv run mypy`: no issues in 61 source files.
  - `uv run pytest`: 547 passed, 1 skipped, run against a freshly built native
    extension staged in a temporary package.
  - First `uv run maturin develop` attempt: `os error 32`, the file was open in
    running `fsrs_cards` API processes whose venv `fsrs_full.pth` points at this
    `src`. The temporary-package run used `target/maturin/_native.dll` from the
    same build.
  - 2026-12-03 in-tree: the consumer had released the file, so
    `uv run maturin develop` installed the extension and `uv run pytest` reported
    547 passed, 1 skipped.
- **Risks and limitations:**
  - The seconds API measures raw wall-clock elapsed time and bypasses the
    Python study-day/engine-day clamp. Documentation states this; the scheduling
    path continues to use `elapsed_engine_days`.
  - Parity with `fsrs-rs` is semantic, not bit-for-bit: upstream evaluates in
    `f32`, while this core is `f64` and bit-exact to `py-fsrs`.
  - The in-tree extension must be rebuilt after a consumer releases
    `_native.pyd`; a stale `.pyd` would raise `AttributeError` in the new tests.
    This was resolved on 2026-12-03 and `maturin develop` now reinstalls cleanly
    once the file is not held.
  - Version stays `0.4.1` and `api-surface.json` is unchanged: this is a
    native-only additive surface, not a consumer import. A release version bump
    remains a packaging decision for the next release.
  - `docs/SDLC-GOVERNANCE.md` Appendix C still describes `_native` as "14
    functions + NativeScheduler"; the actual count is now 16. That process
    document needs owner-approved wording.
- **Owner approval:** approved with the implementation plan on 2026-12-02.
- **Commit links:** none yet; this record is part of the working-tree change.
