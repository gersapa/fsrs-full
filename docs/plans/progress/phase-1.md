# Phase 1 — Rust workspace and native module skeleton

- **Date:** 2026-11-04
- **Gate:** G1 (native module loadable)
- **Result:** **PASS**
- **Plan section:** `AGENTS.md` §8 S1

## Environment

| Tool | Version | Command |
|---|---|---|
| rustc | 1.97.0 (2d8144b78 2026-07-07) | `rustc --version` |
| cargo | 1.97.0 (c980f4866 2026-06-30) | `cargo --version` |
| uv | 0.12.17 (635500036 2026-09-18, x86_64-pc-windows-msvc) | `uv --version` |
| maturin | 1.16.0 | `uv run maturin --version` |
| Python | 3.11 (`abi3-py311` wheel, `cp311-abi3-win_amd64`) | — |

`rust-toolchain.toml` pins channel `1.97.0` with `rustfmt` + `clippy`; no toolchain
change was needed.

## 1. Workspace manifests

Created:

```text
Cargo.toml                     workspace root (+ Cargo.lock, committed)
crates/fsrs-full-core/Cargo.toml
crates/fsrs-full-py/Cargo.toml
crates/fsrs-full-cli/Cargo.toml
```

Root manifest:

```toml
[workspace]
resolver = "2"
members = ["crates/fsrs-full-core", "crates/fsrs-full-py", "crates/fsrs-full-cli"]

[workspace.package]
version = "0.2.0"
edition = "2021"
rust-version = "1.77"
license = "MIT"

[workspace.dependencies]
fsrs = "=6.6.2"          # exact pin: the version bundled by fsrs-rs-python 0.9.3
rand = "0.9"
thiserror = "2"
pyo3 = { version = "0.30", features = ["extension-module", "abi3-py311"] }
clap = { version = "4", features = ["derive"] }
fsrs-full-core = { path = "crates/fsrs-full-core", version = "0.2.0" }
```

`crates/fsrs-full-core` uses `lib.name = "fsrs_full_core"`; `crates/fsrs-full-py`
is `crate-type = ["cdylib"]` with `lib.name = "_native"` (maturin renames it to
`fsrs_core/_native.pyd` from `module-name`); `crates/fsrs-full-cli` declares the
`fsrs-full-cli` binary.

Resolved versions (`Cargo.lock`, committed):

```text
fsrs      6.6.2
pyo3      0.30.1   (pyo3-ffi 0.30.1)
clap      4.6.7
rand      0.9.5    (0.10.3 also present, pulled in by fsrs itself)
thiserror 2.0.21
```

## 2. Core crate skeleton (`fsrs-full-core`)

`src/lib.rs` re-exports the nine modules from the plan: `error`, `params`,
`types`, `memory`, `scheduler`, `fuzz`, `optimizer`, `policy`, `review`, plus the
public types (`FsrsError`, `SchedulerParams`, `ReviewRecord`, `CardState`,
`MemoryState`, `Rating`, `ReviewInput`, `ReviewResult`, `SchedState`).

| File | Contents |
|---|---|
| `error.rs` | `FsrsError` (`OutOfBounds{index,value,lower,upper}`, `InvalidRetention`, `InvalidSteps`, `InvalidMaximumInterval`, `InvalidState`, `Optimizer(String)`), `FsrsError::kind()`, `FsrsResult<T>` |
| `types.rs` | `Rating` (`Again=1..Easy=4`), `SchedState` (`New=0..Relearning=3`), `MemoryState`, `CardState`, `ReviewInput`, `ReviewResult` |
| `params.rs` | `SchedulerParams`, `WEIGHT_COUNT`, `STABILITY_MIN`, `INITIAL_STABILITY_MAX`, `MIN/MAX_DIFFICULTY`, `LOWER`, `UPPER`, `FUZZ_RANGES`, `decay()`, `factor()`, `validate()`, `bound_violations()` |
| `memory.rs` | `clamp_stability`, `clamp_difficulty` (implemented), the nine FSRS-6 formulas (signatures only) |
| `scheduler.rs` | `review(&ReviewInput, &SchedulerParams) -> FsrsResult<ReviewResult>` |
| `fuzz.rs` | `fuzz_range(f64, u32) -> (u32,u32)`, `apply_fuzz(f64, u32, Option<f64>) -> u32` |
| `optimizer.rs` | `build_items(&[Vec<(u8,u32)>]) -> FsrsResult<Vec<fsrs::FSRSItem>>`, `compute_parameters(Vec<FSRSItem>, bool, Option<usize>) -> FsrsResult<Vec<f32>>` |
| `policy.rs` | `MIN_OPTIMIZATION_REVIEWS = 400`, `RECOMMENDED_OPTIMIZATION_REVIEWS = 1_000`, `OPTIMIZATION_DUE_DAYS = 30`, `OptimizationStatus`, `optimization_status(...)` |
| `review.rs` | `ReviewRecord { card_id, rating, delta_t, sequence }` |

Behaviour bodies are `todo!()` (Phase 2 / Phase 3) with `let _ = (...)` bindings so
the skeleton compiles warning-free; no `todo!()` sits in a `const` or type
definition. The bounds table, discriminants and `FUZZ_RANGES` are copied verbatim
from `py-fsrs 6.3.2` / plan §6.2 T13.

`optimizer.rs` already uses the real `fsrs` types, verified against the pinned
crate source: `fsrs::FSRSItem { reviews: Vec<FSRSReview> }`,
`fsrs::FSRSReview { rating: u32, delta_t: u32 }`,
`fsrs::ComputeParametersInput { train_set, card_ids, progress, enable_short_term,
num_relearning_steps, training_config }` (exactly six fields, matching T6).

## 3. PyO3 module (`fsrs-full-py`)

`src/lib.rs` exposes exactly the seven functions the Python layer will call, with
the final signatures from the plan:

```python
validate_config(weights, desired_retention, learning_steps_us, relearning_steps_us, maximum_interval) -> None
review(state, step, stability, difficulty, rating, elapsed_engine_days,
       weights, desired_retention, learning_steps_us, relearning_steps_us,
       maximum_interval, enable_fuzzing, fuzz_draw=None)
       -> (state, step, stability, difficulty, interval_micros)
retrievability(weights, desired_retention, stability, elapsed_engine_days) -> float
compute_parameters(sequences, enable_short_term=True, num_relearning_steps=None) -> list[float]
fuzz_range(interval_days, maximum_interval) -> (int, int)
optimization_status(review_count, card_count, last_optimized_at_review_count=None,
                    last_optimized_days_ago=None) -> dict
build_items(sequences) -> list[list[tuple[int, int]]]
```

Bodies currently raise `NotImplementedError` (the PyO3 equivalent of `todo!()`);
argument extraction, arity and defaults are final and exercised by the smoke
script below. `review` returns a tuple, never a dict. `#[pymodule] fn _native`
registers the functions and `__version__`.

`crates/fsrs-full-py/Cargo.toml` carries one deliberate lint exception:

```toml
[lints.clippy]
too_many_arguments = "allow"   # `review` takes 13 positional args by contract
```

Otherwise clippy (default lints, `-D warnings`) is clean.

## 4. CLI crate (`fsrs-full-cli`)

`clap = "4"` with `derive`; `main` parses nothing yet and prints the crate
version:

```text
> cargo run -q -p fsrs-full-cli
fsrs-full-cli 0.2.0 (commands are added in phase 5)

> cargo run -q -p fsrs-full-cli -- --version
fsrs-full-cli 0.2.0
```

## 5. Packaging switch (hatchling → maturin)

`pyproject.toml`: `[build-system]` replaced, `[tool.hatch.build.targets.wheel]`
and `[tool.hatch.build.targets.sdist]` removed, `[tool.maturin]` added. `[project]`,
`[project.scripts]`, `[dependency-groups]`, `[tool.ruff]`, `[tool.mypy]` and
`[tool.pytest.ini_options]` are byte-identical to Phase 0.

```toml
[build-system]
requires = ["maturin>=1.7,<2"]
build-backend = "maturin"

[tool.maturin]
manifest-path = "crates/fsrs-full-py/Cargo.toml"
python-source = "src"
module-name = "fsrs_core._native"
features = ["pyo3/extension-module"]
```

`.gitignore` gained:

```text
target/
src/fsrs_core/_native.*
!src/fsrs_core/_native.pyi
```

The negation is required: `_native.*` would otherwise swallow the hand-written
stub `src/fsrs_core/_native.pyi`, which must be tracked.

## 6. Type stub

`src/fsrs_core/_native.pyi` documents all seven functions with full type hints
(`Sequence[float]`, `int | None`, `tuple[int, int | None, float, float, int]`,
`dict[str, int | bool]`), units (microseconds, engine days), the `ValueError`
contract for `validate_config`, the "elapsed days are inputs" rule, and the
reason `compute_parameters` has no `current_parameters` argument.

## 7. Gate commands and real output

All commands run from `D:\OpenCode_GermanSP\fsrs_optimizer`.

### `cargo fetch` / `cargo tree -p fsrs-full-core -i fsrs`

```text
fsrs v6.6.2
└── fsrs-full-core v0.2.0 (D:\OpenCode_GermanSP\fsrs_optimizer\crates\fsrs-full-core)
```

Single resolved version — the pin holds. **This is the stop-condition check: it
passes.**

### `cargo build --workspace`

```text
   Compiling fsrs v6.6.2
   Compiling fsrs-full-core v0.2.0 (D:\OpenCode_GermanSP\fsrs_optimizer\crates\fsrs-full-core)
   Compiling fsrs-full-cli v0.2.0 (D:\OpenCode_GermanSP\fsrs_optimizer\crates\fsrs-full-cli)
   Compiling fsrs-full-py v0.2.0 (D:\OpenCode_GermanSP\fsrs_optimizer\crates\fsrs-full-py)
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 34.43s
```

Exit code 0, zero warnings. `cargo check --workspace --all-targets` afterwards:
`Finished dev profile in 7.74s`, exit 0, zero warnings.

### `cargo clippy --workspace -- -D warnings`

```text
    Checking fsrs-full-core v0.2.0 (D:\OpenCode_GermanSP\fsrs_optimizer\crates\fsrs-full-core)
    Checking fsrs-full-py v0.2.0 (D:\OpenCode_GermanSP\fsrs_optimizer\crates\fsrs-full-py)
    Checking fsrs-full-cli v0.2.0 (D:\OpenCode_GermanSP\fsrs_optimizer\crates\fsrs-full-cli)
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 1.01s
```

Exit code 0 (clean). One lint had to be fixed on the way: `manual_clamp` fired on
`difficulty.max(MIN).min(MAX)` in `clamp_difficulty`, replaced with
`difficulty.clamp(MIN_DIFFICULTY, MAX_DIFFICULTY)` (bounds are constants, so the
panic branch is unreachable; identical results for every finite input).

### `cargo fmt --all --check`

Exit code 0 (after one `cargo fmt --all` pass to normalise import ordering and the
`LOWER` array wrapping).

### `cargo test -p fsrs-full-core`

```text
running 0 tests

test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s

running 0 tests

test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
```

(No Rust tests yet; scheduler/optimizer tests arrive with their ports.)

### `uv run maturin develop`

```text
🍹 Building a mixed python/rust project
🐍 Not using a specific python interpreter (automatically generating windows import library)
🔗 Found pyo3 bindings with abi3-py3.11 support
📡 Using build options features from pyproject.toml
   Compiling fsrs-full-core v0.2.0 ...
   Compiling pyo3 v0.30.1
   Compiling fsrs-full-py v0.2.0 ...
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 8.20s
📦 Built wheel for abi3 Python ≥ 3.11 to %TEMP%\...\fsrs_full-0.2.0-cp311-abi3-win_amd64.whl
✏️ Setting installed package as editable
🛠 Installed fsrs-full-0.2.0
```

Exit code 0.

### Import of the native module

```text
> uv run python -c "import fsrs_core._native as n; print(sorted(x for x in dir(n) if not x.startswith('__')))"
['build_items', 'compute_parameters', 'fuzz_range', 'optimization_status', 'retrievability', 'review', 'validate_config']
```

`uv run python docs/plans/progress/phase-1-smoke.py` (kept as evidence):

```text
symbols: ['build_items', 'compute_parameters', 'fuzz_range', 'optimization_status', 'retrievability', 'review', 'validate_config']
version: 0.2.0
doc: FSRS-6 core, implemented in Rust.
file: D:\OpenCode_GermanSP\fsrs_optimizer\src\fsrs_core\_native.pyd
fuzz_range: NotImplementedError -> fsrs_core._native.fuzz_range is not implemented yet (later phase of the FSRS Full plan)
review: NotImplementedError -> fsrs_core._native.review is not implemented yet (later phase of the FSRS Full plan)
retrievability: NotImplementedError -> fsrs_core._native.retrievability is not implemented yet (later phase of the FSRS Full plan)
validate_config: NotImplementedError -> fsrs_core._native.validate_config is not implemented yet (later phase of the FSRS Full plan)
build_items: NotImplementedError -> fsrs_core._native.build_items is not implemented yet (later phase of the FSRS Full plan)
compute_parameters: NotImplementedError -> fsrs_core._native.compute_parameters is not implemented yet (later phase of the FSRS Full plan)
optimization_status: NotImplementedError -> fsrs_core._native.optimization_status is not implemented yet (later phase of the FSRS Full plan)
```

Every call site above passed full argument lists (including a 21-float weight
vector, `fuzz_draw=None`, `learning_steps_us`/`relearning_steps_us` and keyword
defaults), so arity, defaulting and extraction are proven, not assumed.

### `uv run pytest`

```text
85 passed, 2 skipped in 0.57s
```

Identical to the Phase 0 baseline (`85 passed, 2 skipped`). The native module is
deliberately not wired into any test yet.

### Static checks (unchanged gates from Phase 0)

```text
uv run mypy        -> Success: no issues found in 44 source files   (was 43 + _native.pyi)
uv run ruff check  -> All checks passed!
```

### `uv build` (wheel sanity, not a gate)

```text
Successfully built dist\fsrs_full-0.2.0.tar.gz
Successfully built dist\fsrs_full-0.2.0-cp311-abi3-win_amd64.whl
```

Release build of the sdist took 43.88 s. Wheel contents (169,168 bytes):

```text
fsrs_core/_native.pyd   232960 bytes   (abi3, cp311+)
fsrs_core/_native.pyi     6880 bytes
fsrs_core/...            (all vendored modules + py.typed)
fsrs_full-0.2.0.dist-info/{METADATA,WHEEL,entry_points.txt,licenses/LICENSE,sboms,RECORD}
```

`import fsrs_core` still works and still does **not** import py-fsrs:

```text
fsrs_core 0.2.0
fsrs imported: False
```

(A6 is not asserted by a test yet — that test lands in Phase 4.)

## 8. PyO3 / maturin friction on Windows

1. **ABI3 wheel built without a Python import library.** maturin printed
   *"Not using a specific python interpreter (automatically generating windows
   import library)"* and produced a `cp311-abi3-win_amd64` wheel. No
   `python3x.lib` ship-out was needed; `PYO3_PYTHON` never had to be set.
2. **`uv run` re-syncs on every invocation.** Because the backend is now
   maturin, each `uv run ...` re-materialises the editable install
   (`Uninstalled 1 package / Installed 1 package`, ~40 ms). Harmless, but it means
   `uv run pytest` output is preceded by two install lines.
3. **Hardlink warning.** `warning: Failed to hardlink files; falling back to full
   copy` appears because `%TEMP%`/cache and `D:` are on different volumes. Cosmetic;
   set `UV_LINK_MODE=copy` to silence it.
4. **`cargo package` metadata warning during `uv build`.** maturin shells out to
   `cargo package --list`, which warns `manifest has no documentation, homepage or
   repository`. Cosmetic; no repository URL exists yet, so no field was invented.
5. **PowerShell stderr noise.** `cargo build 2>&1` turns progress lines into
   `ErrorRecord`s and makes `$LASTEXITCODE` reporting confusing. Gate commands were
   re-run through `cmd /c "..."` to get trustworthy exit codes.
6. **Editable install location.** `maturin develop` drops `_native.pyd` **into the
   source tree** (`src/fsrs_core/_native.pyd`) and installs a path file, so the
   wheel build and the dev build share the same import path. Hence the `.gitignore`
   entry — and the `!src/fsrs_core/_native.pyi` negation so the stub stays tracked.

## 9. Deviations from the letter of the plan (and why)

| Plan text | What was done | Why |
|---|---|---|
| "Add `.gitignore` entries for `target/` and `src/fsrs_core/_native.*`" | added, plus `!src/fsrs_core/_native.pyi` | `_native.*` would otherwise ignore the hand-written stub, which the plan requires |
| `params.rs` named `ParameterSet` in §5 | type is `SchedulerParams`, as named in the S1 prompt and in `ReviewInput`/`SchedulerParams` signatures | the S1 prompt is the authoritative spec for this phase |
| `FsrsError` variants listed bare | `InvalidRetention`/`InvalidSteps`/`InvalidMaximumInterval`/`InvalidState` are unit variants; only `OutOfBounds` carries fields | kept exactly as specified; detailed formatting is Phase 2's job |
| `optimizer.rs` "build_items returns `Vec<fsrs::FSRSItem>`" | implemented as specified, verified against `fsrs 6.6.2` source | avoids a second, divergent item representation |

Nothing outside `D:\OpenCode_GermanSP\fsrs_optimizer` was created or modified;
the reference repositories were only read.

## 10. Gate summary

| Gate item | Result |
|---|---|
| `cargo build --workspace` | PASS — exit 0, 34.43 s cold, no warnings |
| `cargo clippy --workspace -- -D warnings` | PASS — exit 0 |
| `cargo fmt --all --check` | PASS — exit 0 |
| `cargo test -p fsrs-full-core` | PASS — 0 tests, compiles |
| `import fsrs_core._native` | PASS — 7 symbols, `__version__` 0.2.0 |
| `uv run pytest` | PASS — 85 passed, 2 skipped |
| `cargo tree -p fsrs-full-core -i fsrs` | PASS — `fsrs v6.6.2` only |
| `uv run mypy` / `uv run ruff check` | PASS — 44 files / clean |
| Wheel contains `_native` | PASS — `fsrs_core/_native.pyd` 232,960 bytes |

**Next:** Phase 2 (scheduler port) — starts with the `E.powf` vs `math.e ** x` ulp
probe, then `params.rs` validation, `memory.rs` formulas, `scheduler.rs` state
machine, `fuzz.rs`, and the parity suite against
`tests/parity/fixtures/scheduler_golden.jsonl`.
