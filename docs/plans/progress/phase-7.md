# Phase 7 - Documentation and handover

Date: 2026-11-04T11:28:18-07:00

## Deliverables

| File | State | Content |
|---|---|---|
| `README.md` | rewritten | what it is, why it exists, install, quick start for **both** scheduling and optimisation, the two CLIs, exit codes, migration notes, performance with its caveats, dev commands, layout |
| `docs/architecture.md` | rewritten | layering with the native boundary, the Rust/Python boundary, the parity contract and the f32/f64 split, quirks reproduced on purpose, study days, review flow, queue, module responsibilities, **upstream sync** |
| `docs/optimization.md` | new | thresholds, due rule, item construction with its four traps, why `current_parameters` is ignored, the small-corpus short circuit, error messages, precision |
| `AGENTS.md` | replaced | current project guidance: invariants, commands, amended acceptance criteria, quirks not to fix, file map, fixture regeneration, Windows gotchas, scope boundary |
| `.gitattributes` | new | `* text=auto eol=lf`, with `*.jsonl` / `*.csv` marked `-text` so git never rewrites the byte-sensitive fixtures |
| `.git` | initialised | single initial commit `71b3081`, 136 files |

## Corrections the old docs needed

The vendored `README.md` and `docs/architecture.md` still described the previous
package, and several statements were now actively false:

- "A Python FSRS-6 scheduling core that wraps the official `py-fsrs`" - no longer true;
  py-fsrs is a dev-only parity reference.
- "It contains no ... optimizer code" - the optimizer is now central to the package.
- A "py-fsrs adapter" section documenting the `synthetic_last_review` workaround, which
  the Rust engine made unnecessary.
- "Optimizer" listed under *Future modules*.
- A `Status` section pointing at a plan file outside this repository.
- The package layout missing `crates/`, `benchmarks/`, `parity/` and `_native`.

## Verification after writing the docs

```
$ uv run pytest -v     -> 455 passed, 1 skipped in 133.24s
$ uv run mypy           -> 52 files, clean
$ uv run ruff check     -> All checks passed
$ uv run pytest tests/parity/test_independent_differential.py -v -> 3 passed in 74.55s
$ git status --short    -> clean
$ git log --oneline     -> 1 commit
```

The independent differential was re-run specifically so the claim in the README
("0 mismatches over 687,426 reviews") rests on data this phase observed rather than
on a prior report.

## Repository

`git init` produced one commit rather than a synthetic phase-by-phase history. The
phase narrative lives in `docs/plans/progress/phase-0..7.md`, and inventing commits
that did not happen would misrepresent how the code was built.

Staged: 136 files. Excluded by `.gitignore`: `target/`, `dist/`, caches, the built
`_native.pyd`, and the two large parity fixtures (`scheduler_golden.jsonl` ~278 MB,
`scheduler_corpus.jsonl` ~139 MB). `ulp_probe.csv` (3.24 MB) is committed because
`cargo test` reads it, and `reviews_5000.jsonl` (0.53 MB) because the Rust CLI test
compares against it.

## Handover notes

1. **`maturin develop --release` before any benchmark.** Documented in AGENTS.md,
   README, and enforced by a build-profile sniff in both benchmarks.
2. **`--repeat 25` for the optimizer benchmark.** 5 repetitions of a 70 ms fit is
   noise on this hardware.
3. **A7 and A8 are recorded as amended**, with the reasoning, in AGENTS.md section 3,
   so a future maintainer does not "restore" an unmeasurable criterion.
4. **The consumer app still has its own `fsrs_rs_python` adapter.** Swapping the
   dependency alone would leave two optimizers in the process. README's migration
   section says to delete it and use `RustOptimizer`.
