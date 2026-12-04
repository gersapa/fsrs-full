# CHANGE-07 — Correct the optimizer benchmark's release-build heuristic

- **Status / date:** verified, 2026-12-04.
- **Class:** P (compatible fix). No X component: no FSRS formula, rounding rule,
  native ABI, upstream pin, parity fixture or measured benchmark value changes.
  Only the diagnostic that labels the installed extension as debug or release.
- **Objective:** make `build_profile_note()` in `benchmarks/bench_optimizer.py`
  classify the current release extension correctly, so an A8 run is not
  accompanied by a false "likely-debug" warning.
- **Requirement IDs:** A7/A8 (their measurements require a release build);
  NFR-PERF-001 … NFR-PERF-008 (performance gates).
- **Rationale:** `bench_scheduler.py` raises its debug-size heuristic to
  1,200,000 bytes, but `bench_optimizer.py` still used 800,000. The release
  extension grew to 864,256 bytes, which is above 800,000 but well below the
  debug build's 2,101,248 bytes. Every release optimizer run was therefore
  labelled `likely-debug` and printed the "run `maturin develop --release`"
  warning even though the installed extension already was a release build. The
  timings themselves were unaffected, but the contradictory label invites a
  reader to discard valid evidence.
- **Dependencies:** the current release extension size; the scheduler
  benchmark's threshold at `benchmarks/bench_scheduler.py:159`.
- **Affected modules/interfaces:**
  - `benchmarks/bench_optimizer.py` — one comparison in
    `build_profile_note()` (`800_000` → `1_200_000`).
- **In scope:**
  1. Align the optimizer benchmark's release/debug size threshold with the
     scheduler benchmark's threshold.
- **Out of scope:**
  - benchmark methodology, corpora, seeds, repeat counts or measured results;
  - the A7/A8 pass criteria;
  - any library, native, parity or packaging change;
  - a version bump or release artifact.
- **Acceptance criteria:**
  - the 864,256-byte release extension is classified `likely-release` with no
    warning;
  - a debug extension of 2,101,248 bytes is still classified `likely-debug`;
  - the optimizer benchmark still passes A8 and the scheduler benchmark still
    passes A7;
  - `uv run ruff check` and the full suite do not regress.
- **Tests:** the heuristic is benchmark diagnostic code and has no pytest
  coverage; validation is executing both benchmarks against a release build, as
  recorded below.
- **Verification commands:**
  ```console
  uv run ruff check
  uv run maturin develop --release
  uv run python benchmarks/bench_optimizer.py --repeat 25
  uv run python benchmarks/bench_scheduler.py --calls 250000 --repeat 3
  uv run pytest
  ```
- **Evidence (2026-12-04):**
  - Release extension installed in-tree by `uv run maturin develop --release`:
    864,256 bytes, SHA-256 `cf7e7b6b…`, matching the release wheel's extension.
  - `uv run python benchmarks/bench_optimizer.py --repeat 25`:
    `build_profile: likely-release` (`_native.pyd is 864256 bytes`), no warning;
    A8 PASS with median 1.12x (5,000 logs) and 1.07x (20,000 logs).
  - `uv run python benchmarks/bench_scheduler.py --calls 250000 --repeat 3`:
    `likely-release`; A7 PASS at 5.23x (235,549 vs 44,997 reviews/s).
  - `uv run pytest`: 552 passed, 1 skipped in 36.43 s, exit 0 (release build).
  - `uv run ruff check`: all checks passed.
- **Documentation updates:** none. No document stated the 800,000-byte
  threshold; `AGENTS.md` commands and acceptance criteria are unchanged.
- **Risks and limitations:** the heuristic remains a size approximation. A
  future release extension larger than 1,200,000 bytes would again be labelled
  debug; revisit both benchmark thresholds together when the extension size
  changes materially.
- **Owner approval:** owner approved committing this fix in this session on
  2026-12-04.
- **Commit links:** the commit that lands this record.
