# CHANGE-04 — Expose the injected fuzz draw on the scheduler engine

- **Status / date:** verified, 2026-11-23.
- **Class:** E. Additive, backward-compatible keyword-only parameter on the
  `SchedulerEngine` port and both engines. No change to fuzz semantics, FSRS
  math, rounding, the native crate, the native ABI, or parity fixtures.
- **Objective:** let callers of `SchedulerEngine.review` supply the uniform fuzz
  draw that `fsrs_core._native` and `NativeScheduler` already accept, instead of
  the adapter hard-coding `None` and always using the crate RNG.
- **Requirement IDs:** REQ-SCHED-001 (inject a fuzz draw into one review),
  REQ-API-001 (optional keyword on `SchedulerEngine.review`).
- **Rationale:** the native review boundary has accepted `fuzz_draw` since the
  scheduler port was built, because the parity harness feeds the same draw to
  both implementations. The Python adapter discarded it, so consumers and unit
  tests could not make a fuzzed review reproducible even though the Rust layer
  supported it. Exposing the existing argument closes that gap without touching
  the scheduling logic.
- **Dependencies:** the unchanged native contract
  (`crates/fsrs-full-py/src/lib.rs`, `src/fsrs_core/_native.pyi`);
  `SchedulerEngine`, `RustFsrsEngine`/`PyFsrsEngine`, `ReferencePyFsrsEngine`.
- **Affected modules/interfaces:**
  - `src/fsrs_core/ports/scheduler_engine.py` — `review(..., *, fuzz_draw)`.
  - `src/fsrs_core/adapters/fsrs/engine.py` — validate the draw, pass it to
    `NativeScheduler.review`.
  - `src/fsrs_core/adapters/fsrs/reference_engine.py` — accept the keyword for
    structural compatibility, reject a supplied draw.
  - `tests/unit/adapters/test_engine.py` — new coverage.
  - `Cargo.toml`, `pyproject.toml`, `src/fsrs_core/__init__.py` — version
    `0.4.1`.
- **In scope:**
  1. `fuzz_draw: float | None = None` as a keyword-only argument on
     `SchedulerEngine.review` and both engine implementations.
  2. `RustFsrsEngine.review` validates `0.0 <= fuzz_draw < 1.0` when a draw is
     supplied and raises `ValidationError` otherwise, then forwards the draw to
     the native handle instead of `None`.
  3. `ReferencePyFsrsEngine.review` raises `SchedulerEngineError` when a draw is
     supplied, because py-fsrs cannot inject one.
  4. Tests: identical outcome for the same draw; draws inside
     `_native.fuzz_range(...)` including the reachable `high + 1`; `fuzzing=False`
     ignores a valid draw; out-of-range draws raise; the omitted/`None` path is
     unchanged; the reference engine rejects a draw.
- **Out of scope:**
  - fuzz-range computation, rounding, clamps, or the crate RNG;
  - S/D transitions, interval formulas, state machine;
  - any native crate, PyO3 signature, parity fixture, or ABI change;
  - seeded RNG or stream-level determinism.
- **Acceptance criteria:** the seven behaviours above hold, A1–A23 do not
  regress, and the default (`fuzz_draw=None`) path is byte-identical to the
  previous behaviour.
- **Tests:**
  - `tests/unit/adapters/test_engine.py::test_same_fuzz_draw_produces_an_identical_outcome`
  - `tests/unit/adapters/test_engine.py::test_fuzz_draws_land_inside_the_native_fuzz_range`
  - `tests/unit/adapters/test_engine.py::test_fuzzing_false_ignores_the_draw`
  - `tests/unit/adapters/test_engine.py::test_out_of_range_fuzz_draw_is_rejected`
  - `tests/unit/adapters/test_engine.py::test_omitting_the_draw_preserves_the_default_path`
  - `tests/unit/adapters/test_engine.py::test_reference_engine_rejects_a_fuzz_draw`
- **Verification commands:**
  ```console
  uv run pytest tests/unit/adapters/test_engine.py
  uv run pytest
  uv run mypy
  uv run ruff check .
  cargo check --workspace        # refreshes Cargo.lock for the 0.4.1 bump
  ```
- **Evidence:** `tests/unit/adapters/test_engine.py` exits 0 (21 passed); the
  full `uv run pytest` suite exits 0; `uv run mypy` reports no issues in 61
  source files; `uv run ruff check .` reports all checks passed;
  `cargo check --workspace` exits 0 and rewrites the three workspace crates in
  `Cargo.lock` to `0.4.1`.
- **Risks and limitations:** the `[0, 1)` check lives in the Python adapter; the
  native entry points still accept any finite `float` and the contract documents,
  rather than enforces, the range. The injected draw only affects Review-state
  intervals of three days or more while fuzzing is enabled, matching py-fsrs.
  `ReferencePyFsrsEngine` cannot reproduce injected-draw fuzzing, so parity
  comparisons remain unfuzzed (`fuzzing=False`) or Rust-side only.
- **Owner approval:** requested with this change.
- **Commit links:** lands with this change on `feature/fuzz-draw`.
