# CHANGE-06 — Expose seconds-resolution retrievability on the planning port

- **Status / date:** verified, 2026-12-03.
- **Class:** E (additive, backward-compatible public API). No X component: no
  FSRS formula, rounding rule, native ABI, upstream pin or fixture generation
  changes, and no existing code path changes. The adapter gains one new
  pass-through method; the planning port gains one new method.
- **Objective:** let schedule policy reach seconds-resolution retrievability
  through `PlanningMath` instead of importing the private
  `fsrs_core._native` module.
- **Requirement IDs:** REQ-PLAN-008 (planning-port exposure); builds on
  REQ-PLAN-007 and REQ-NATIVE-001 from `CHANGE-05`.
- **Rationale:** `CHANGE-05` added the native seconds functions, but the
  consumer application's architecture test forbids importing
  `fsrs_core._native`. The native stub alone is not a runtime API. Without a
  port method, the primitive is unreachable by the only supported consumer
  boundary.
- **Dependencies:** `CHANGE-05` native functions
  `retrievability_seconds` / `retrievability_at_seconds`; the existing
  `PlanningMath` protocol and `RustFsrsEngine` validation mapping
  (`ValueError` → `ValidationError`, other failures → `SchedulerEngineError`).
- **Affected modules/interfaces:**
  - `src/fsrs_core/ports/planning.py` — `PlanningMath.retrievability_at_seconds`.
  - `src/fsrs_core/adapters/fsrs/engine.py` — `RustFsrsEngine`
    implementation delegating to `_native.retrievability_at_seconds`.
  - `tests/architecture/test_planning_api.py`,
    `tests/unit/adapters/test_planning_math.py`,
    `tests/parity/test_planning_parity.py` — surface, behavior and bit-for-bit
    pass-through coverage.
  - Documentation: `docs/architecture.md`, `docs/parity-report.md`, `README.md`,
    `AGENTS.md`, `docs/plans/future/fsrs-rs-v5.2.0-gap.md`.
- **In scope:**
  1. Add `retrievability_at_seconds(stability, seconds_elapsed: int, decay)`
     to the `PlanningMath` protocol with raw-seconds semantics documented.
  2. Implement it on `RustFsrsEngine` as a bit-for-bit pass-through to the
     native function, with the same validation mapping as `retrievability_at`.
  3. Cover the surface in the architecture test, representative values, return
     type, invalid scalars and negative/overflow seconds, and bit-for-bit
     equality between the engine wrapper and `_native`.
- **Out of scope:**
  - any change to `SchedulerEngine`, application services or the review path;
  - any new persistence, policy or write method;
  - any FSRS formula, rounding, native ABI, dependency or fixture change;
  - a version bump or release artifact.
- **Acceptance criteria:**
  - `PlanningMath` and `RustFsrsEngine` expose
    `retrievability_at_seconds(stability, seconds_elapsed, decay)`;
  - at exact day multiples (`seconds = days * 86_400`) it equals
    `retrievability_at(stability, days, decay)` bit for bit;
  - the engine wrapper equals `_native.retrievability_at_seconds` bit for bit
    over the parity grids;
  - negative seconds, `>= 2**32` seconds, non-positive/non-finite stability and
    non-negative decay raise `ValidationError`;
  - existing behavior and the full suite do not regress.
- **Tests:**
  - `tests/architecture/test_planning_api.py` —
    `test_engine_exposes_the_planning_math_surface` now asserts the new
    protocol and engine method.
  - `tests/unit/adapters/test_planning_math.py` — representative values, exact
    day-multiple equality, return type, and invalid arguments
    (`retrievability_at_seconds(0.0, ...)`, `-1`, `2**32`, zero decay).
  - `tests/parity/test_planning_parity.py` —
    `test_engine_retrievability_at_seconds_matches_native_bit_for_bit`.
- **Verification commands:**
  ```console
  uv run pytest tests/architecture/test_planning_api.py \
    tests/unit/adapters/test_planning_math.py \
    tests/parity/test_planning_parity.py
  uv run ruff check
  uv run mypy
  uv run pytest
  ```
- **Evidence (2026-12-03):**
  - Targeted planning tests: 33 passed, exit 0.
  - `uv run ruff check`: all checks passed.
  - `uv run mypy`: no issues in 61 source files.
  - `uv run pytest`: 552 passed, 1 skipped in 112.61 s, exit 0.
- **Documentation updates:**
  - `docs/architecture.md` — planning-math table row and native/port exposure
    paragraph.
  - `docs/parity-report.md` §11 — engine pass-through note.
  - `docs/plans/future/fsrs-rs-v5.2.0-gap.md` — retrievability entry now names
    the port exposure.
  - `README.md` — planning-primitives bullet.
  - `AGENTS.md` — file map and amended acceptance criterion A20 (three → four
    pure primitives).
  - `docs/plans/changes/CHANGE-05.md` — status and evidence updated; port
    exposure noted as moving to this record.
- **Risks and limitations:**
  - The seconds API measures raw wall-clock time and bypasses the study-day
    clamp; callers must not use it where `elapsed_engine_days` semantics are
    required. This is documented on the protocol.
  - `docs/plans/api-surface.json` is unchanged: it records importable module
    symbols, and this change adds a protocol method, not a module symbol.
  - The acceptance criterion A20 counted three primitives; it is amended to
    four here, following the existing A7/A8 amendment practice.
- **Owner approval:** requested by the owner through the consumer-side review
  on 2026-12-03.
- **Commit links:** none yet; this record is part of the working-tree change.
