# FSRS Full — project guidance

FSRS-6 **scheduling and parameter optimization, both in Rust**, shipped as one Python
package. Distribution `fsrs-full`, import package `fsrs_core`, native module
`fsrs_core._native`.

This file is current project guidance. It replaced the original build plan once the
build was finished; the plan's history lives in `docs/plans/progress/phase-0.md` …
`phase-7.md`.

**Process authority:** [`docs/SDLC-GOVERNANCE.md`](docs/SDLC-GOVERNANCE.md) governs how
changes are scoped, verified, and released. Read it before starting a change; it is
self-contained and does not depend on a sibling repository's governance.

---

## 1. Invariants — do not break these

1. **Bit-exact parity.** Scheduler floats are compared as `struct.pack("<d", x)`,
   optimizer parameters as `struct.pack("<f", x)`. There is no tolerance anywhere, and
   adding one is a regression, not a fix.
2. **The `fsrs` crate pin is exact**: `fsrs = "=6.6.2"`. A caret range lets a routine
   `cargo update` change the optimizer's output.
3. **f64 for the scheduler, f32 for the optimizer.** Never unify. Widen f32 → f64 only
   on the way out to Python.
4. **Round-half-to-even.** `f64::round_ties_even()`. Never `round()`, never `as i64`.
5. **`E.powf(x)`, not `.exp()`.** The ulp probe test enforces a zero difference against
   Python's `math.e ** x`.
6. **No `datetime`, timezone, or UUID in Rust.** Elapsed days arrive as an `i64`.
7. **`import fsrs_core` must not import `fsrs` (py-fsrs).** Enforced by AST scan and
   fresh-interpreter `sys.modules` checks.
8. **Optimization never reschedules, never persists.** It returns 21 floats.
9. **Only `adapters/fsrs/` may import `_native` or `fsrs`.** `kernel/`, `domain/`,
   `ports/`, `application/` may not.

## 2. Commands

```console
# build
uv sync --all-groups
uv run maturin develop              # dev build (fast compile, slower runtime)
uv run maturin develop --release    # REQUIRED before benchmarking
uv build                            # wheel + sdist into dist/

# test
uv run pytest                       # full suite, ~2 min
uv run pytest tests/unit/application/test_forecast.py -v   # schedule forecasts
uv run pytest tests/integration/test_cli_simulate.py -v     # deck export + commands
uv run pytest tests/parity -v       # the parity contract; never weaken
cargo test --workspace              # 11 CLI + 81 core + 3 ulp probe
uv run mypy
uv run ruff check
cargo clippy --workspace --all-targets -- -D warnings
cargo fmt --all -- --check

# benchmark
uv run python benchmarks/bench_scheduler.py
uv run python benchmarks/bench_optimizer.py --repeat 25

# reference-repo check
uv run python scripts/check_a10.py
```

**Always `--release` before reading a benchmark.** `maturin develop` produces a 1.16 MB
debug extension that measures ~1.79×; the release extension is 495 KB and measures
~3.13×. Both benchmarks sniff the `.pyd` size and print which build they are timing —
believe that line.

**`--repeat 25` for the optimizer.** Five repetitions of a ~70 ms fit is noise. The
measured spread on this hardware is ±20%, which is larger than the entire effect being
measured.

**Keep inspection output small.** Cap command results at about 40 lines using `rg`, `head`,
`tail`, or `sed -n`; read files with targeted offsets instead of dumping whole files, and do not
re-read files already in context. Report the relevant excerpt, not the full log; check the exit
code when piping so a failure is not hidden by `tail`. The `/context` total is cumulative, so
this applies from the first tool call, not only after a document is added.

## 3. Acceptance criteria, as amended

| # | Criterion |
|---|---|
| A1 | every pre-existing `fsrs-core` test passes, unmodified |
| A2 | 0 scheduler mismatches over ≥ 250,000 single reviews |
| A3 | 0 mismatches over ≥ 5,000 multi-review chains |
| A4 | bit-identical 21-parameter vectors vs `fsrs-rs-python 0.9.3` |
| A5 | no removal or rename of the 45 consumer symbols across 21 modules; additive public symbols such as `PlanningMath` are allowed |
| A6 | `import fsrs_core` does not import py-fsrs |
| A7 | scheduler ≥ **2×** the old `py-fsrs` adapter, **measured on a release build** |
| A8 | optimizer **no material regression** (median ≥ 0.95×) and **no torch** |
| A9 | `fsrs-full optimize` works end to end on a JSONL export |
| A10 | nothing written outside this directory |
| A11 | schedule forecasts are deterministic for a fixed seed and replicate count |
| A12 | schedule forecasts honour study days, DST, learning steps and daily limits |
| A13 | forecast results carry `method` and `assumptions`; schedule and upstream values are never averaged |
| A14 | simulation is read-only: no `save`, `commit`, `claim_daily_slot` or schema change |
| A15 | `simulate` and `optimal_retention` are bit-identical to `fsrs-rs-python 0.9.3` for the same config and seed |
| A16 | invalid probability rows, zero deck/horizon and over-deck cards return `SimulationError`, never panic |
| A17 | the upstream wrapper never sees a `datetime`, timezone or UUID; `fsrs = "=6.6.2"` stays pinned |
| A18 | synthetic histories are deterministic for a fixed seed and their JSONL is accepted by `fsrs-full optimize` |
| A19 | `next_interval`, `retrievability_at` and `fuzz_bounds` are bit-identical to the transcribed FSRS Helper reference over the documented grids |
| A20 | `PlanningMath` exposes exactly the four pure primitives on `PyFsrsEngine`; read-only replay remains `ReviewReplayer` with no save or commit |
| A21 | no persistence schema, repository port, review-log or policy change is introduced |
| A22 | `NativeScheduler` reuses validated parameters and preserves review, preview and retrievability results |
| A23 | Tier 1/2 performance changes preserve parity and do not reduce the A7 ratio |

**A7 was amended** to name the release build, because the original gate command built a
debug extension and would have failed at 1.79× for no real reason.

**A8 was amended** from "≥ 1.0× fsrs-rs-python" to "no material regression". The
original was not adjudicable: both paths execute the same `fsrs 6.6.2` training loop
(~75% of wall time), so only the Python glue can differ, and this machine's noise is
±20%. Three runs of the same 20,000-log corpus produced 0.99×, 1.09× and 1.59×. The
durable facts are: no torch, best-case ratio ≥ 1.0× on both corpora, ceiling ≈ 1.35×.
**The scheduler is the speed story; the optimizer is not.**

**A20 was amended** for `CHANGE-06`: `PlanningMath` gained
`retrievability_at_seconds`, so schedule policy can reach the seconds-resolution
primitive without importing `fsrs_core._native`. The port remains pure math; no
policy, persistence or write method was added.

## 4. Quirks reproduced on purpose

Do not "fix" any of these. They are pinned by tests because parity means matching the
reference, including its bugs.

- **Fuzzing can overshoot its own `hi` bound by one day.** The reference clamps to
  `maximum_interval`, not to `hi`.
- **The optimizer returns its starting vector on small corpora.** `fsrs 6.6.2` filters
  outliers, then gives up below 8 surviving items. 400- and 1,000-log corpora
  legitimately produce no change. "Optimized" ≠ "changed".
- **`initial_difficulty(Again) ≈ 6.4133`**, not 10.0.
- **`current_parameters` is ignored by the fit.** `compute_parameters` had no parameter
  input; the app passed it for nothing. Reproduced, not fixed.
- **`_native.fuzz_range` takes an `int`**, not a float or a `timedelta`, and may return
  `lo > maximum_interval` for small caps.
- **`_native.fuzz_bounds` is not `fuzz_range`.** It is FSRS Helper's
  `get_fuzz_range`: no `< 3` early exit, delta from the original interval,
  cap-before-round, `last_interval + 1` lower bound, final `low = min(low, high)`.
  Do not merge the two.
- **Planning decay is negative.** `next_interval` and `retrievability_at` take
  `-w[20]` (for example `-0.1542`), not the positive weight.

## 5. Where things live

```text
crates/fsrs-full-core/src/    params, memory, scheduler, fuzz, optimizer, policy, review
crates/fsrs-full-core/src/simulation.rs   upstream simulator wrapper (guards + plain DTOs)
crates/fsrs-full-py/src/      the 14 PyO3 functions and NativeScheduler (fsrs_core._native)
crates/fsrs-full-cli/         batch binary
src/fsrs_core/_native.pyi     the native contract with units (microseconds!)
src/fsrs_core/ports/planning.py  PlanningMath: next_interval, retrievability_at,
                                 retrievability_at_seconds, fuzz_bounds
src/fsrs_core/adapters/fsrs/  RustFsrsEngine, RustOptimizer, py-fsrs mapping,
                              reference_engine.py (dev only)
src/fsrs_core/domain/simulation.py       forecast, scenario and retention DTOs
src/fsrs_core/ports/simulation.py        aggregate simulator port
src/fsrs_core/adapters/fsrs/simulation.py  RustSimulationEngine (native -> DTOs)
src/fsrs_core/application/forecast_service.py  schedule, upstream and hybrid forecasts
src/fsrs_core/application/simulation_service.py  thin port wrapper
src/fsrs_core/application/elapsed.py     the shared elapsed-day rule
src/fsrs_core/cli/deck.py                versioned deck export loader
docs/simulation.md            assumptions, deck schema, responsive-cache design
tests/parity/                 the contract: scheduler, optimizer, adversarial,
                              independent_differential
benchmarks/                   bench_scheduler.py, bench_optimizer.py, results/
docs/parity-report.md         what was verified against what, with noise analysis
docs/plans/future/performance-optional.md  deferred performance options and triggers
docs/plans/future/fsrs-rs-v5.2.0-gap.md    upstream capability inventory vs fsrs-rs v5.2.0
docs/optimization.md          thresholds, due rule, item construction
docs/architecture.md          layering, the Rust/Python boundary, upstream sync
docs/SDLC-GOVERNANCE.md       process authority: change classes, gates, risk register
```

## 6. Parity fixtures

`tests/parity/fixtures/` is git-ignored except for `ulp_probe.csv`:

| File | Size | What |
|---|---|---|
| `scheduler_golden.jsonl` | ~278 MB | 265,000 frozen `{case, expected}` records (seed 20260101) |
| `scheduler_corpus.jsonl` | ~139 MB | the cases alone |
| `ulp_probe.csv` | small | committed; `cargo test` needs it |
| `scheduler_failures.json` | written on failure | first 20 mismatches, grouped by field |

Regenerate with:

```console
uv run pytest tests/parity/test_scheduler_parity.py --write-golden
```

Regeneration **must** run through `ReferencePyFsrsEngine`, never the Rust engine — a
self-referential corpus would prove nothing. The corpus generator was repointed to the
reference engine for exactly this reason; do not undo it.

`tests/parity/test_independent_differential.py` uses a *different* seed (20261104) and
its own generator, so the frozen fixture is never the only evidence.

## 7. Upstream sync

Two upstreams can move; see "Upstream sync" in `docs/architecture.md` for the full
procedure.

- **`fsrs` crate** (optimizer): change the pin, then `cargo tree -i fsrs` must show one
  version and `tests/parity/test_optimizer_parity.py` must stay bit-identical.
- **`py-fsrs`** (scheduler): the scheduler is a **port**, not a dependency. Diff
  `scheduler.py` against 6.3.2, port any change by hand, regenerate the golden corpus,
  and require zero mismatches.

Never bump either without a green parity run.

## 8. Windows gotchas that have already cost time

- PowerShell turns native stderr into `ErrorRecord`s. Take exit codes via
  `cmd /c "… 2>&1"` or `$LASTEXITCODE` after a redirect, never from the pipeline.
- PowerShell's `>` writes **UTF-16** with a BOM. Use the CLI's own `--output`, or
  `Out-File -Encoding utf8`, when the other side expects UTF-8.
- `uv` warns about cross-volume hardlinks; `UV_LINK_MODE=copy` silences it.
- `maturin develop` writes `_native.pyd` into the source tree. `.gitignore` needs
  `!src/fsrs_core/_native.pyi` so the stub is not swallowed by the ignore rule.
- `Grep`ping for `fsrs` matches `fsrs_core`. Anchor the pattern.

## 9. Scope boundary

All FSRS logic is Rust. What stays in Python is calendar bookkeeping (timezone, DST,
study days), DTOs, services, ports, and `parameters_hash`. If a change would put FSRS
math in Python or a `datetime` in Rust, it is wrong.

Planning **policy** stays in the consuming app: weighted interval selection, easy days,
advance/postpone, flatten, schedule break, sibling dispersion, due-date writes and audit
rows. `fsrs-full` exposes only the pure math (`PlanningMath`) and read-only replay
(`ReviewReplayer`); it never owns collection data or writes a card.
