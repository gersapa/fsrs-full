# Phase 0 — Baseline and parity harness

- **Date:** 2026-11-04
- **Gate:** G0 (baseline frozen)
- **Result:** **PASS**

## Commands run

Working directory: `D:\OpenCode_GermanSP\fsrs_optimizer`.
Reference repositories were read only; nothing outside the working directory was
created or modified.

### 1. Vendor the reference library

```powershell
$src = 'D:\_Projects\Kuremo\fsrs-core'
$dst = 'D:\OpenCode_GermanSP\fsrs_optimizer'
$xd  = @('__pycache__','.mypy_cache','.pytest_cache','.ruff_cache','.venv','dist','.git','build','.claude')
robocopy "$src\src\fsrs_core" "$dst\src\fsrs_core" /E /XD $xd /NFL /NDL /NJH /NJS /NP
robocopy "$src\tests"         "$dst\tests"         /E /XD $xd /NFL /NDL /NJH /NJS /NP
robocopy "$src\docs"          "$dst\docs"          /E /XD $xd /NFL /NDL /NJH /NJS /NP
Copy-Item "$src\LICENSE"        "$dst\LICENSE"        -Force
Copy-Item "$src\.python-version" "$dst\.python-version" -Force
Copy-Item "$src\.gitignore"     "$dst\.gitignore"     -Force
Copy-Item "$src\README.md"      "$dst\README.md"      -Force   # required by pyproject `readme`
```

Result: `src/fsrs_core`, `tests`, `docs`, `LICENSE`, `.python-version`,
`.gitignore`, `README.md` copied with cache directories excluded
(0 `__pycache__` / cache files present afterwards).

### 2. Install and verify

```powershell
uv sync --all-groups
uv run python -c "import fsrs_core, fsrs; print(fsrs_core.__version__)"
# -> 0.2.0
```

Resolved/installed: `fsrs==6.3.2`, `fsrs-rs-python==0.9.3`, `maturin==1.16.0`,
`pytest==9.2.0`, `ruff==0.17.3`, `mypy==2.4.1`, `tzdata==2026.6`.

### 3. Pre-existing test suite (unmodified)

```powershell
uv run pytest
```

```text
85 passed, 2 skipped in 0.59s
```

The two skips are the new parity placeholders (`test_scheduler_parity` and the
gated `test_write_golden`). Every pre-existing test passes unmodified.

Static gates (already clean, so later phases start from a green baseline):

```text
uv run mypy   -> Success: no issues found in 43 source files
uv run ruff check -> All checks passed!
```

### 4. Generate the corpus

```powershell
uv run python -m tests.parity.corpus
```

```json
{"single": 260000, "chains": 5000}
```

Elapsed: 30.96 s. Output: `tests/parity/fixtures/scheduler_corpus.jsonl`,
**145,217,584 bytes** (138.5 MiB).

Running the generator twice produced byte-identical output (SHA-256
`C9CF52DAE2E4910F826A677D9A8020009F506B5289A8DB9A5A0372AA7AC11D32`), so the
corpus is deterministic.

### 5. Freeze the golden reference results

```powershell
uv run pytest tests/parity/test_scheduler_parity.py --write-golden -q -p no:cacheprovider
```

```text
s..                                                                      [100%]
```

Elapsed: 103.8 s. Output: `tests/parity/fixtures/scheduler_golden.jsonl`,
**291,096,999 bytes** (277.6 MiB).

Verified:

```text
lines = 265000  ({single: 260000, chain: 5000})
steps = 347699
outcomes/step length mismatches = 0
non-finite (NaN/Infinity) hits = 0
state coverage = {NEW: 7564, LEARNING: 120308, REVIEW: 112954, RELEARNING: 106873}
rating coverage = {1: 77988, 2: 82669, 3: 108943, 4: 78099}
```

Five sampled records (first/last single, first/last chain, one mid-corpus) were
replayed through the reference engine and matched the stored expectation
exactly.

## Corpus composition

| Item | Value |
|---|---|
| Full single-review cartesian product | 2,969,568 cases |
| Sampled single-review cases | 260,000 |
| Multi-review chains | 5,000 (5–30 reviews each) |
| Total review steps | 347,699 |
| Parameter vectors | default, 3 seeded random, upper-bound, lower-bound (6) |
| `desired_retention` | 0.70, 0.80, 0.90, 0.95 |
| `learning_steps` | `()`, `(1m)`, `(1m,10m)`, `(10s)`, `(1m,10m,1d)` |
| `relearning_steps` | `()`, `(10m)`, `(10m,1d)` |
| `maximum_interval` | 30, 365, 36500 |
| `enable_fuzzing` | `False` (deterministic; fuzz ranges covered in Phase 2) |
| `stability` | 0.001, 0.1, 1, 10, 100, 1000 |
| `difficulty` | 1.0, 5.0, 10.0 |
| `elapsed_engine_days` | 0, 1, 2, 7, 30, 365, 4000 |
| `rating` | 1..4 |
| States | NEW, LEARNING steps `0..len` (incl. one past end), REVIEW, RELEARNING steps `0..len` (incl. one past end) |

Selection is `random.Random(20260101).sample(range(total), 260000)`, so the
selection itself is deterministic and the full product is never materialised.

## Files created or changed

Copied verbatim from the reference (excluding caches):

- `src/fsrs_core/**` (package source; `__init__.py` then edited for version)
- `tests/**` (unit, contract, integration, architecture, `conftest.py`, `helpers.py`)
- `docs/architecture.md`, `docs/db-contract.md`
- `LICENSE`, `.python-version`, `.gitignore`, `README.md`

Changed:

- `pyproject.toml` — `fsrs-full` 0.2.0, Rust-facing description, `tzdata` as the
  only runtime dependency, `fsrs` / `fsrs-rs-python` / `maturin` in the dev
  group, `optimizer` extra removed, `fsrs-full` script added. Hatchling retained
  for Phase 1.
- `src/fsrs_core/__init__.py` — version `0.2.0`, `fsrs-full` docstring.
- `.gitignore` — added `tests/parity/fixtures/` (generated fixtures exceed 20 MB).

New:

- `rust-toolchain.toml` (`1.97.0`, rustfmt + clippy)
- `src/fsrs_core/cli/main.py` (Phase 0 placeholder; exits 1)
- `tests/__init__.py`, `tests/parity/__init__.py`
- `tests/parity/conftest.py` (`--write-golden` option)
- `tests/parity/corpus.py` (deterministic matrix + chains)
- `tests/parity/reference_scheduler.py` (`run_case`)
- `tests/parity/test_scheduler_parity.py` (skipped parity test + golden writer)
- `tests/parity/fixtures/scheduler_corpus.jsonl` (git-ignored)
- `tests/parity/fixtures/scheduler_golden.jsonl` (git-ignored)
- `docs/plans/progress/phase-0.md` (this file)
- `uv.lock` (generated by `uv sync`)

## Reference-repo integrity (A10 pre-check)

```powershell
git -C D:\_Projects\Kuremo\fsrs-core status --short   # (empty)
git -C D:\_Projects\fsrs_cards     status --short   # (empty)
```

Neither reference repository has any new change.

## Surprises / notes

1. The reference suite reports **85** tests, not ~84; all pass.
2. `fsrs_core.kernel.ids` types are `typing.NewType(UUID)`, not classes, so the
   corpus constructs ids as `UserId(UUID("..."))` (fixed constants, no
   `uuid4()`).
3. `PyFsrsEngine._scheduler` builds a fresh `fsrs.Scheduler` for every call.
   That dominates corpus generation time (347,699 reference reviews in ~104 s),
   and is a useful baseline for the Phase 2 speed comparison.
4. At the lower parameter bound `w[20] = 0.1` the decay becomes `-0.1` and
   `FACTOR = 0.9**-10 - 1 ≈ 1.867`; `desired_retention ** (1/DECAY)` becomes
   `retention**-10`, so intervals are very large but still clamped to
   `maximum_interval`. No `NaN`/`Infinity` appeared anywhere in the corpus.
5. All corpus configs use `enable_fuzzing=False`. Fuzz range equality and
   injected-draw equality are Phase 2 concerns (trap T8).
6. `interval_days` is `0` for every non-`REVIEW` outcome even when the raw
   interval is minutes — confirmed in the golden data.
7. The generated golden fixture is 291 MB, so `tests/parity/fixtures/` is
   `.gitignore`d as the plan allows; it is reproducible in ~105 s.

## Gate status

| Check | Status |
|---|---|
| Original tests green, unmodified | PASS — `85 passed, 2 skipped` |
| Golden corpus has >= 250,000 single reviews | PASS — 260,000 |
| Golden corpus has >= 5,000 chains | PASS — 5,000 |
| Corpus regeneration byte-identical | PASS |
| No writes outside working directory | PASS — both reference repos clean |
