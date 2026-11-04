# Phase 4 — Python integration (gate G4)

Date: 2026-11-04
Phase prompt: `AGENTS.md` §8 S4, with §4 (scope boundary) and §13 (easy-to-miss
reference behaviour).
References read in full before starting: `docs/plans/optimizer-reference.md`,
`docs/plans/api-surface.json`, `src/fsrs_core/ports/scheduler_engine.py`.

Starting state: Phases 0–3 complete, G0–G3 passed, `fsrs_core._native` exporting the
7 functions, 302 Python tests passing, mypy strict clean over 44 files.

## 1. What changed

| File | Change |
|---|---|
| `src/fsrs_core/adapters/fsrs/reference_engine.py` | **New.** The previous py-fsrs engine, moved verbatim, class renamed `ReferencePyFsrsEngine`. Dev/parity only; still imports `fsrs`. |
| `src/fsrs_core/adapters/fsrs/engine.py` | **Rewritten.** `RustFsrsEngine` implements `SchedulerEngine` over `fsrs_core._native`. Also defines `PyFsrsEngine = RustFsrsEngine` (see §6.1). |
| `src/fsrs_core/adapters/fsrs/__init__.py` | Exports `PyFsrsEngine` and `RustFsrsEngine`. Deliberately does **not** re-export the reference engine, so importing the package never imports py-fsrs. |
| `src/fsrs_core/adapters/fsrs/optimizer.py` | **New.** `RustOptimizer` (+ `build_sequences`): grouping, ordering, the three reference error messages, and the native status mapping. |
| `src/fsrs_core/ports/optimizer.py` | **New.** `ParameterOptimizer` protocol (`optimize`, `status`). |
| `src/fsrs_core/domain/optimizer.py` | **New.** `OptimizationFit`, `OptimizationStatus`, `OptimizationOutcome`. |
| `src/fsrs_core/domain/__init__.py` | Re-exports the three new DTOs. |
| `src/fsrs_core/kernel/errors.py` | `InsufficientReviewHistory(ValidationError)` added; `OptimizerUnavailable` re-documented as "native module missing". |
| `src/fsrs_core/application/optimizer_service.py` | **New.** `OptimizerService`: `status`, `fit`, `optimize`. No `UnitOfWork`, no repository, no preset write. |
| `src/fsrs_core/application/__init__.py` | Re-exports `OptimizerService`. |
| `tests/architecture/test_import_boundaries.py` | **Rewritten.** py-fsrs *and* `fsrs_core._native` are adapter-only; per-layer assertions for kernel/domain/ports/application; two fresh-interpreter checks (A6). |
| `tests/architecture/test_api_surface.py` | **New.** Reads `docs/plans/api-surface.json`, 21 modules / 45 symbols. |
| `tests/unit/adapters/test_optimizer_adapter.py` | **New**, 9 tests: sequence construction, the three messages, status mapping, service wiring. |
| `tests/parity/reference_scheduler.py`, `tests/parity/corpus.py` | Import `ReferencePyFsrsEngine` instead of `PyFsrsEngine` — the golden corpus must stay the *reference's* output. No fixture was regenerated or edited. |

Nothing under `crates/`, `tests/parity/fixtures/`, `AGENTS.md`, `D:\_Projects\Kuremo\fsrs-core`
or `D:\_Projects\fsrs_cards` was written in this phase.

`pyproject.toml` was verified, not changed: `fsrs` appears only in
`[dependency-groups] dev`, never in `[project] dependencies`.

## 2. `SchedulerEngine` conformance

Signatures are untouched; `RustFsrsEngine` matches the protocol member for member.

| Port method | Implementation |
|---|---|
| `validate_config` | `_native.validate_config(weights, retention, learning_us, relearning_us, max_interval)`; `ValueError` → `InvalidSchedulerConfig`. |
| `review` | `_native.review(...)`; `due_raw = at + timedelta(microseconds=interval_micros)`; `interval_seconds = max(0, interval_micros // 1_000_000)`; `interval_days = interval_seconds // 86_400 if state_after is REVIEW else 0`; `elapsed_study_days` / `elapsed_engine_days` echoed, never derived. |
| `preview` | Four `review` calls with `fuzzing=False`. |
| `retrievability` | `0.0` when `last_review is None or stability is None`; else `_native.retrievability(...)`. |

Step conversion is one helper, `_steps_us`:
`round(step / timedelta(microseconds=1))` per step, recomputed per call (a config
carries two tiny tuples; caching by object identity would buy nothing and risk
staleness). No `datetime`, `timedelta`, `ZoneInfo` or UUID crosses into Rust.

Fuzzing needs no Python code: `_native.review(..., enable_fuzzing, fuzz_draw=None)`
fuzzes internally with the crate RNG, so `fuzz_range` is not called by the adapter at
all. Range parity is asserted directly against `_native.fuzz_range` in
`tests/parity/test_scheduler_parity.py`.

## 3. Optimizer adapter and service

`build_sequences` groups by `card_id` (first-seen order), sorts each card by
`(review_time, id)`, and emits `[(int(rating), elapsed_study_days), ...]`. The
cumulative-snapshot rule is **not** duplicated in Python: `_native.compute_parameters`
builds the items, so there is exactly one implementation of it.

`RustOptimizer.optimize` reproduces the reference adapter's order and texts verbatim:

| Condition | Message | Type |
|---|---|---|
| `len(logs) < 400` | `"{n} reviews; at least 400 are required"` | `InsufficientReviewHistory` |
| no review with `delta_t > 0` | `"no reviews span more than one study day, so no long-term fit is possible"` | `InsufficientReviewHistory` |
| fitted length ≠ 21 | `"optimizer returned {n} parameters, expected 21"` | `InsufficientReviewHistory` |

`current_parameters` is accepted and discarded (`del`), with a comment, because
`fsrs 6.6.2` never seeds from it (T6). `test_current_parameters_do_not_influence_the_fit`
pins that: `optimize(logs, ())` and `optimize(logs, (0.5,) * 21)` return the same
vector.

`OptimizerService` has no `UnitOfWork`, no repository import, and no persistence path;
`test_service_fits_and_evaluates_without_lasting_state` asserts two calls see the same
history.

## 4. API-surface audit (A5)

`tests/architecture/test_api_surface.py` parametrises over the JSON itself — 21 test
cases, one per module — and asserts `hasattr(module, symbol)` with the module and
symbol named in the failure. Plus one test that `PyFsrsEngine` is callable where the
app imports it.

**21 modules, 45 symbols:**

| Module | Symbols |
|---|---|
| `fsrs_core` | `__version__` |
| `fsrs_core.adapters.fsrs.engine` | `PyFsrsEngine` |
| `fsrs_core.application.effective_config` | `EffectiveConfigResolver` |
| `fsrs_core.application.review_service` | `ReviewService` |
| `fsrs_core.application.stats_service` | `StatsService` |
| `fsrs_core.domain.card` | `Card` |
| `fsrs_core.domain.config` | `DailyLimits`, `SchedulerConfig` |
| `fsrs_core.domain.dto` | `LapseCounts`, `RatingCounts`, `ReviewPreview`, `ReviewResult`, `StatsSummary` |
| `fsrs_core.domain.overrides` | `RetentionSource` |
| `fsrs_core.domain.preset` | `SchedulingPreset` |
| `fsrs_core.domain.review_log` | `ReviewLog` |
| `fsrs_core.domain.settings` | `UserSettings` |
| `fsrs_core.kernel.clock` | `Clock`, `SystemClock` |
| `fsrs_core.kernel.enums` | `Rating`, `State` |
| `fsrs_core.kernel.errors` | `CardNotFound`, `ConcurrencyConflict`, `DailyLimitExceeded`, `DuplicateReview`, `FsrsCoreError`, `InvalidReviewTime`, `PresetInUse`, `PresetNotFound`, `SettingsNotFound`, `ValidationError` |
| `fsrs_core.kernel.ids` | `CardId`, `PresetId`, `ReviewLogId`, `UserId` |
| `fsrs_core.kernel.study_calendar` | `StudyCalendar` |
| `fsrs_core.kernel.study_day` | `StudyDay` |
| `fsrs_core.ports.repositories` | `CardRepository`, `DailySlotKind`, `PresetRepository`, `ReviewLogRepository`, `UserSettingsRepository` |
| `fsrs_core.ports.scheduler_engine` | `SchedulerEngine` |
| `fsrs_core.ports.unit_of_work` | `UnitOfWork`, `UnitOfWorkFactory` |

All 45 resolve.

## 5. Layer firewall (A6)

`test_import_boundaries.py` now enforces:

1. Only `adapters/fsrs` may import `fsrs` / `fsrs.*` **or** `fsrs_core._native` — and
   `from fsrs_core import _native` is detected too (the AST walker expands
   `ImportFrom` names, so `fsrs_core._native` cannot hide behind a plain `import`).
2. `kernel/`, `domain/`: no adapters, application, ports, `sqlalchemy`, `fastapi`,
   `torch`, no engine of any kind.
3. `ports/`: no adapters, application, third-party, no engine.
4. `application/`: no adapters, no engine (it may use `ports`, `domain`, `kernel`).
5. `import fsrs_core` in a **fresh interpreter** leaves `fsrs` out of `sys.modules`.
6. `import fsrs_core.adapters.fsrs` likewise — this is what proves the
   `PyFsrsEngine` alias did not drag `ReferencePyFsrsEngine` in.

Evidence, outside pytest:

```
$ uv run python -c "import sys, fsrs_core; print('py-fsrs loaded by import fsrs_core:', 'fsrs' in sys.modules); print('native loaded:', 'fsrs_core._native' in sys.modules)"
py-fsrs loaded by import fsrs_core: False
native loaded: False
```

## 6. Where the old adapter's behaviour was **not** obviously reproducible

### 6.1 `PyFsrsEngine` had to live in `engine.py`, not only in `__init__.py`

The app imports `from fsrs_core.adapters.fsrs.engine import PyFsrsEngine`, so aliasing
the name only in the package `__init__` leaves the app-facing module path broken. The
first `test_api_surface.py` run caught exactly that. Fix: `engine.py` ends with
`PyFsrsEngine = RustFsrsEngine` (an alias, not a subclass, so no dispatch back to
py-fsrs is possible), and `__init__.py` re-exports it.

### 6.2 Error taxonomy: two error sources became one call

The reference built the `fsrs.Scheduler` first, then called `review_card`. A bad weight
vector therefore surfaced as `InvalidSchedulerConfig`, while every other failure became
`SchedulerEngineError`. `_native.review` validates and schedules in one call, so the two
cases arrive as the same `ValueError`. The adapter distinguishes them by the message
prefixes that are part of the documented native contract
(`"One or more parameters are out of bounds:"`, `"Expected 21 parameters"`): those map
to `InvalidSchedulerConfig`, everything else to `SchedulerEngineError`. Behaviour is
unchanged for both paths; the discriminator is new and is the only place the adapter
inspects a message. `retrievability` maps the same way (the reference also built a
scheduler there).

### 6.3 `interval_seconds` is floor division, not `int(total_seconds())`

The reference computed `max(0, int((due - at).total_seconds()))` — truncation toward
zero — and the native result is a plain microsecond count. The adapter uses
`interval_micros // 1_000_000`, i.e. floor. The two differ only for negative intervals,
which the engine never produces, and the `max(0, ...)` clamp is preserved either way.
The parity suite compares against the reference on 347,699 real reviews with zero
mismatches, including the sub-second learning steps.

### 6.4 `duration_ms` is accepted and ignored

`review(..., duration_ms=...)` is still in the port and still passed by `ReviewService`,
but FSRS-6 has no duration term. Verified against the installed reference:
`py-fsrs 6.3.2`'s `Scheduler.review_card` receives `review_duration` and only forwards it
to the `ReviewLog` it returns — no formula reads it. The Rust `review` has no such
parameter, so the adapter documents the no-op rather than inventing a use.

### 6.5 `status` could not call `_native` from the application layer

The S4 prompt says `OptimizerService.status` calls `_native.optimization_status`
directly, while task 6 of the same prompt forbids `application/` from importing
`fsrs_core._native`. The firewall rule wins (it is the one under test), so
`status` is a method on the `ParameterOptimizer` port, implemented by `RustOptimizer`,
and the service just delegates. This is the one place where the implementation
deviates from the literal prompt text; the port gained one method beyond the prompt's
snippet, documented in its docstring. The service still computes nothing about FSRS
itself and still has no persistence.

### 6.6 The "no long-term fit" guard is decided from the sequences, not from `build_items`

Calling `_native.build_items` just to test emptiness would build the whole item list
twice (up to ~12,700 items on the 20,000-log corpus). The adapter instead checks
`any(delta_t > 0)` over the sequences. Equivalent: a snapshot is only emitted after a
review whose `delta_t > 0`, and that review is part of the snapshot, so
`build_items(...) == []` ⟺ no positive gap exists. `long_term_review_cnt() > 0` can
never filter out a snapshot that was just emitted.

### 6.7 Domain DTOs are tuples, not lists

`OptimizationFit.parameters` and `OptimizationOutcome.previous_parameters` are
`tuple[float, ...]`, coerced in `__post_init__`, matching the rest of `domain/`
(frozen + slots + tuple fields, so the DTO stays hashable). The native boundary still
returns a `list`, which the adapter converts once.

### 6.8 The reference engine still exists, and still matters

`tests/parity/corpus.py` builds legal chains by *running* an engine. Pointing it at the
new default would have made the corpus self-referential (Rust validating Rust), so both
`corpus.py` and `reference_scheduler.py` now import `ReferencePyFsrsEngine` explicitly.
The frozen fixtures were not regenerated; the parity suite replays the Phase 0 golden
data unchanged.

## 7. Gate evidence

```
$ uv run maturin develop
🛠 Installed fsrs-full-0.2.0

$ uv run pytest
337 passed, 1 skipped in 58.94s

$ uv run mypy
Success: no issues found in 49 source files

$ uv run ruff check
All checks passed!
```

Test-count arithmetic: 302 before this phase; `+23` in `test_api_surface.py` (21 module
cases + the non-empty guard + the engine-name check), `+3` in
`test_import_boundaries.py` (ports layer, fresh-interpreter `fsrs_core`, fresh-interpreter
adapter package), `+9` in `tests/unit/adapters/test_optimizer_adapter.py`. Total 337.

The single skip is unchanged from Phase 0: the `--write-golden` fixture regenerator.

Non-regression on the gates that matter:

* `tests/parity/test_scheduler_parity.py` — A2/A3 still green: 260,000 single reviews +
  5,000 chains, 347,699 reviews, **0 mismatches**, now with the Rust engine behind the
  `SchedulerEngine` port rather than only behind `_native`.
* `tests/parity/test_optimizer_parity.py` — A4 still green, 196 tests, bit-identical
  `f32` vectors on all four corpora.

Pre-existing tests were **not modified to pass**. `tests/unit/adapters/test_engine.py`
and every service/contract test now exercise the Rust engine through the unchanged
`PyFsrsEngine` name, which is what A1 asks for.

## 8. Notes for Phase 5 and 7

1. An optimization at 400–1,000 reviews legitimately returns the vector unchanged
   (`fsrs` outlier filtering); `optimize` must not be reported as "changed". The status
   policy is on review count only. No code rejects or flags it.
2. The CLI should call `OptimizerService.optimize(...)` and persist nothing; the preset
   write is the caller's. `OptimizationOutcome.previous_parameters` is there for the
   diff display.
3. `InsufficientReviewHistory` is a `ValidationError`, hence a `ValueError`; a CLI can
   map it to exit code 1 while `OptimizerUnavailable` maps to 3.
4. The reference repos were only read. `D:\_Projects\Kuremo\fsrs-core` reports a clean
   `git status`; `D:\_Projects\fsrs_cards` was **already** dirty before this phase
   (import/export and workbench work in progress — no file this phase opened). No
   command in this phase wrote to either tree.


---

## Orchestrator gate re-run (G4) - 2026-11-04T09:43:37-07:00

```
$ uv run pytest -v     -> 337 passed, 1 skipped in 44.28s
$ uv run mypy           -> Success: no issues found in 49 source files
$ uv run ruff check     -> All checks passed!
```

### A1: the original tests are genuinely unmodified

Diffed every `tests/**/*.py` against the read-only reference tree by SHA-256:

```
identical to reference: 9
modified:               1   architecture/test_import_boundaries.py
missing:                0
new files (ours):      11
```

The single modified file is the one AGENTS.md section 12 explicitly sanctions
("Modified: ... `tests/architecture/test_import_boundaries.py`") to satisfy A6. Its
diff is `+102 / -22`: all three original tests are retained (one renamed to
`test_py_fsrs_and_the_native_module_are_imported_only_by_the_adapter`), plus new
cases for the native module, alias-expanded `from fsrs_core import _native`,
`ports/`, and two fresh-interpreter `sys.modules` checks. No assertion was weakened.

### A6: import boundaries, verified independently of the suite

```
$ uv run python -c "import sys; import fsrs_core; ..."
fsrs in sys.modules after import fsrs_core: False
_native in sys.modules:                     False

$ uv run python -c "import fsrs_core.adapters.fsrs.engine as e; ..."
engine import ok, PyFsrsEngine is RustFsrsEngine
fsrs in sys.modules:                        False
```

Grep of `src/fsrs_core` shows exactly two files importing `_native`
(`adapters/fsrs/engine.py`, `adapters/fsrs/optimizer.py`) and exactly two importing
`fsrs` (`adapters/fsrs/mapping.py`, `adapters/fsrs/reference_engine.py`). `kernel/`,
`domain/`, `ports/` and `application/` import neither.

### A5: API surface

`tests/architecture/test_api_surface.py` reads `docs/plans/api-surface.json` (21
modules, 45 symbols) rather than a hand-copied list, so it stays in sync with
`scripts/collect_api_surface.py`. It caught a real break on its first run:
`PyFsrsEngine` was only defined in the package `__init__`, while the consumer app
imports it from `fsrs_core.adapters.fsrs.engine`. Now aliased in both places.

### Accepted deviation: `OptimizerService.status` goes through the port

The prompt asked `application/` to call `_native.optimization_status` directly while
simultaneously forbidding `application/` from importing `_native`. That is
contradictory; the firewall is the architectural requirement and wins. `status`
became a method on the `ParameterOptimizer` port, implemented by `RustOptimizer`.
This is strictly better than the prompt: the application layer now has no knowledge
of the native module at all.

### A10: STATUS CHANGED - not caused by this project

`D:\_Projects\Kuremo\fsrs-core` is still clean. `D:\_Projects\fsrs_cards` is now
dirty (29 modified, 10 untracked). It was clean at gate G0. **Confirmed by the user
as their own in-flight work** ("I'm running some changes through the owner of the
repo"), so this is not attributable to FSRS Full. The changes are a
coherent, unrelated feature stream - scoped export levels, workbench `ExportMenu`,
decision record 0055, generated API client, sync/transfer docs - with mtimes of
04:02-04:18, while Phase 4 ran at 09:40. Nothing in this project writes outside
`D:\OpenCode_GermanSP\fsrs_optimizer`. Flagged to the user; A10 will be re-checked
at G6.

**Gate G4: PASS** (A1, A5, A6 green; A10 unaffected by us but externally dirty).
Advancing to Phase 5.

### A10 evidence method, revised

Because `fsrs_cards` legitimately carries the owner's parallel work, "git status is
empty" is not a usable A10 test there. A baseline of both repositories (HEAD, dirty
file list, per-file SHA-256) is now frozen in `docs/plans/a10-baseline.json`:

```
fsrs-core   branch=feat/fsrs-core                        head=e03a8f43bdbe  dirty=0
fsrs_cards  branch=feature/deck-browser-and-summary      head=8606cf5cfb09  dirty=39
```

`scripts/check_a10.py` re-reads that snapshot and reports any file added, removed or
rewritten since, plus any HEAD movement. A10 at G6 therefore becomes: nothing in
either repository changed without an explanation, and `fsrs-core` never changed at
all - which is a stronger and more honest claim than an empty `git status` on a repo
somebody else is actively using.
