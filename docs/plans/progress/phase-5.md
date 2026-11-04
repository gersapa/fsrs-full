# Phase 5 — CLI (gate G5)

Date: 2026-11-04
Phase prompt: `AGENTS.md` §8 S5, plus §4 (scope boundary), §13 (reference behaviour
that is easy to miss) and `docs/plans/optimizer-reference.md` §4 and §8.

Starting state: Phases 0–4 complete, gates G0–G4 passed. `fsrs_core._native`
exported 7 functions, `RustFsrsEngine`/`PyFsrsEngine` and `RustOptimizer` were
shipping, `OptimizerService` exposed `status`/`fit`/`optimize`, 337 Python tests
passed (1 skipped), mypy strict clean over 49 files, `src/fsrs_core/cli/main.py`
was a placeholder, `crates/fsrs-full-cli/src/main.rs` printed the version.

## 1. What changed

| File | Change |
|---|---|
| `src/fsrs_core/cli/main.py` | **Rewritten.** argparse entry point: `optimize`, `status`, `schedule`, `compare`, `selfcheck`; JSONL/CSV readers; `--format text\|json`; `--output FILE\|-`; exit-code mapping. |
| `src/fsrs_core/cli/_exit.py` | **New.** The five exit codes, shared by `main`, `selfcheck` and `compare`. |
| `src/fsrs_core/cli/selfcheck.py` | **New.** Eleven reviews with expectations captured from `py-fsrs 6.3.2`, compared by IEEE-754 bits. No dev dependency. |
| `src/fsrs_core/cli/compare.py` | **New, dev-only.** Scheduler chain replay against py-fsrs and optimizer fit against `fsrs-rs-python 0.9.3`. Imported lazily by `compare`. |
| `crates/fsrs-full-cli/src/main.rs` | **Rewritten.** `optimize`/`status` over the same JSONL schema, using `fsrs-full-core` directly; `serde`/`serde_json` for the format, `chrono` for timestamp ordering. |
| `crates/fsrs-full-cli/Cargo.toml` | `serde`, `serde_json`, `chrono` added; `assert_cmd` as a dev-dependency. |
| `Cargo.toml` | Workspace entries for `serde`, `serde_json`, `chrono`, `assert_cmd`. |
| `crates/fsrs-full-cli/tests/cli.rs` | **New**, 11 integration tests (assert_cmd + the committed Python fixture). |
| `tests/integration/test_cli_optimize.py` | **New**, 19 tests, all in-process (`main([...])`). |
| `tests/integration/fixtures/reviews_5000.jsonl` | **New fixture**, 5,000 deterministic reviews over 200 cards. |
| `tests/integration/fixtures/reviews_5000_parameters.json` | **New fixture**, the 21 weights this CLI fits on that file. |
| `scripts/generate_cli_fixture.py` | **New.** Regenerates the review fixture; documents provenance. |
| `README.md` | New "Command line" section (schema, commands, exit codes). Rest of the file untouched. |
| `docs/plans/progress/phase-5-cases.py` | **New.** Regenerates the literals embedded in `selfcheck.py`. |

Not touched: `tests/parity/fixtures/*`, `tests/parity/corpus.py`,
`crates/fsrs-full-core/src/{params,memory,scheduler,fuzz}.rs`, `AGENTS.md`, and
either reference repository.

## 2. Command surface

```console
fsrs-full optimize --logs <file.jsonl|file.csv> [--preset <id>] [--current-params <file.json>]
                   [--output <file.json>] [--format json|text]
                   [--last-review-count N] [--days-since-last N]
fsrs-full status   --logs <file> [--preset <id>] [--last-review-count N] [--days-since-last N]
                   [--output <file>] [--format json|text]
fsrs-full schedule --card <file.json> --rating <1-4> --elapsed-days N --config <file.json>
fsrs-full compare  --logs <file> --against-reference [--current-params <file.json>]
fsrs-full selfcheck
```

`fsrs-full-cli` accepts `optimize` and `status` with the same flags over the same
JSONL schema (no CSV: a compiled binary reads one format).

### Exit codes

| Code | `fsrs-full` | `fsrs-full-cli` |
|---|---|---|
| `0` | success; also `status` below 400 reviews (a state, not a failure) | same |
| `1` | insufficient history: `optimize` below 400 (caller-side message) or the adapter's own `InsufficientReviewHistory` (no positive gap, non-21 result) | same |
| `2` | invalid input: unreadable file, malformed row (line number in the message), unsupported extension, bad JSON config | same |
| `3` | `fsrs_core._native` cannot be imported, or a `compare` dev dependency is missing | never produced (no optional imports) |
| `4` | `selfcheck` or `compare` found a mismatch | n/a |

Code `4` is an extension of the S5 table: a verification command that finds a
difference has not had an *input* error, and conflating that with "insufficient
history" would hide it from a script.

### The two "too few reviews" messages

Both are deliberate and both exit `1`:

* **Adapter** (`RustOptimizer.optimize`): `"{n} reviews; at least 400 are required"`.
  Reaches the CLI only when the fit itself raises, e.g. a 400-review corpus with
  no positive gap.
* **Caller** (the CLI, like the app's service layer):
  `"needs at least 400 reviews for this preset; found {n}"`. Used by `optimize`
  after the policy pre-flight and by `status` as its `skip_reason` line.

`optimize` pre-flights with `OptimizerService.status` and refuses below 400 rather
than letting the adapter raise, because "the caller skips" is what the reference
app does. Messages from the core are printed verbatim; the Rust CLI strips the
`optimizer failed: ` `Display` prefix so both binaries print the same sentence.

## 3. Example invocations and exact output

`duration_ms` is a real measurement and varies between runs; every other byte is
deterministic.

### 3.1 `status`

```console
$ fsrs-full status --logs tests/integration/fixtures/reviews_5000.jsonl
preset: (none)
review_count: 5000
card_count: 200
can_optimize: true
recommended: true
is_due: true
reviews_since_last: 5000
next_due_at_review_count: 400
```

Below the floor the command still succeeds and explains why:

```console
$ fsrs-full status --logs reviews_399.jsonl
preset: (none)
review_count: 399
card_count: 16
can_optimize: false
recommended: false
is_due: false
reviews_since_last: 399
next_due_at_review_count: 400
skip_reason: needs at least 400 reviews for this preset; found 399
$ echo $LASTEXITCODE
0
```

### 3.2 `optimize` (text)

```console
$ fsrs-full optimize --logs tests/integration/fixtures/reviews_5000.jsonl
preset: (none)
review_count: 5000
card_count: 200
duration_ms: 30
parameters:
  w[0] = 0.4064897298812866
  w[1] = 3.054896354675293
  w[2] = 12.408101081848145
  w[3] = 12.453758239746094
  w[4] = 6.695704936981201
  w[5] = 0.5137081146240234
  w[6] = 3.3333740234375
  w[7] = 0.0010000000474974513
  w[8] = 1.5189859867095947
  w[9] = 0.5014545917510986
  w[10] = 0.42882591485977173
  w[11] = 1.5609194040298462
  w[12] = 0.028260650113224983
  w[13] = 0.3715090751647949
  w[14] = 1.688848853111267
  w[15] = 0.48487648367881775
  w[16] = 1.5139826536178589
  w[17] = 0.5310895442962646
  w[18] = 0.05474172905087471
  w[19] = 0.25226685404777527
  w[20] = 0.10000000149011612
status:
  review_count: 5000
  card_count: 200
  can_optimize: true
  recommended: true
  is_due: true
  reviews_since_last: 5000
  next_due_at_review_count: 400
previous_parameters:
  w[0] = 0.212
  ...
  w[20] = 0.1542
```

`--format json` emits the same values as one object with sorted keys:

```json
{
  "card_count": 200,
  "duration_ms": 30,
  "parameters": [0.4064897298812866, ...],
  "preset": null,
  "previous_parameters": [0.212, ...],
  "review_count": 5000,
  "status": {
    "can_optimize": true, "card_count": 200, "is_due": true,
    "next_due_at_review_count": 400, "recommended": true,
    "review_count": 5000, "reviews_since_last": 5000
  }
}
```

### 3.3 `schedule`

```console
$ fsrs-full schedule --card card.json --rating 3 --elapsed-days 10 --config config.json
selected_rating: GOOD
at: 2026-01-11T09:00:00+00:00
elapsed_engine_days: 10
retrievability: 0.9
rating state_after step stability              difficulty             interval_days interval_seconds  due_raw
AGAIN  RELEARNING 0    1.3919869729546932     8.341762369296838                  0              600  2026-01-11T09:10:00+00:00
HARD   REVIEW     -    23.246875110466814     6.665995369296838                 23          1987200  2026-02-03T09:00:00+00:00
GOOD   REVIEW     -    32.02672948198672      4.9902283692968386                32          2764800  2026-02-12T09:00:00+00:00
EASY   REVIEW     -    51.253861646812936     3.3144613692968385                51          4406400  2026-03-03T09:00:00+00:00
```

`card.json` is `{"state": 2, "step": null, "stability": 10.0, "difficulty": 5.0,
"last_review": "2026-01-01T09:00:00Z"}`; `config.json` carries the 21
`parameters`, `desired_retention`, `learning_steps`, `relearning_steps` and
`maximum_interval`. `at` is derived (`last_review + elapsed-days`), never the
clock. The table always shows all four ratings; `--rating` names the row being
previewed.

### 3.4 `selfcheck`

```console
$ fsrs-full selfcheck
case  1 new-good                 ok
case  2 new-easy                 ok
case  3 learning-first-step      ok
case  4 learning-past-the-end    ok
case  5 review-next-day          ok
case  6 review-lapse             ok
case  7 relearning-again         ok
case  8 relearning-past-the-end  ok
case  9 maximum-interval-clamp   ok
case 10 empty-steps              ok
case 11 minimum-stability        ok
selfcheck: 11/11 cases match py-fsrs 6.3.2
$ echo $LASTEXITCODE
0
```

### 3.5 `compare` (dev only)

```console
$ fsrs-full compare --logs tests/integration/fixtures/reviews_5000.jsonl --against-reference
scheduler: 200 cards, 5000 reviews, 0 mismatches
optimizer: 5000 reviews, 3247 items, 21 parameters, max |delta| = 0.0, bit-identical: true
compare: PASS
$ echo $LASTEXITCODE
0
```

### 3.6 Failures

```console
$ fsrs-full optimize --logs reviews_399.jsonl
fsrs-full: needs at least 400 reviews for this preset; found 399
$ echo $LASTEXITCODE
1

$ fsrs-full optimize --logs same-day.jsonl        # 400 reviews, all delta_t = 0
fsrs-full: no reviews span more than one study day, so no long-term fit is possible
$ echo $LASTEXITCODE
1

$ fsrs-full optimize --logs broken.jsonl          # line 2 has no "rating"
fsrs-full: broken.jsonl: line 2: missing required field 'rating'
$ echo $LASTEXITCODE
2

$ fsrs-full optimize --logs missing.jsonl
fsrs-full: cannot read missing.jsonl: No such file or directory
$ echo $LASTEXITCODE
2
```

The Rust binary prints the same sentences with its own program name:

```console
$ fsrs-full-cli optimize --logs reviews_399.jsonl
fsrs-full-cli: needs at least 400 reviews for this preset; found 399
$ echo $LASTEXITCODE
1

$ fsrs-full-cli optimize --logs same-day.jsonl
fsrs-full-cli: no reviews span more than one study day, so no long-term fit is possible
$ echo $LASTEXITCODE
1
```

### 3.7 `fsrs-full-cli`

```console
$ fsrs-full-cli --version
fsrs-full-cli 0.2.0

$ fsrs-full-cli status --logs tests/integration/fixtures/reviews_5000.jsonl
preset: (none)
review_count: 5000
card_count: 200
can_optimize: true
recommended: true
is_due: true
reviews_since_last: 5000
next_due_at_review_count: 400

$ fsrs-full-cli optimize --logs tests/integration/fixtures/reviews_5000.jsonl
preset: (none)
review_count: 5000
card_count: 200
duration_ms: 20
parameters:
  w[0] = 0.4064897298812866
  ...
```

## 4. Evidence that both binaries agree

The definition of done is "both binaries produce the SAME parameters for the same
input file". Three independent checks:

1. **Committed fixture.** `tests/integration/fixtures/reviews_5000.jsonl` is read
   by both CLIs. `tests/integration/fixtures/reviews_5000_parameters.json` holds
   the vector the Python CLI produced for it; `crates/fsrs-full-cli/tests/cli.rs::optimize_matches_the_python_cli_fixture`
   runs the Rust binary on the same file and asserts `Vec<f64>` equality with
   that fixture. `tests/integration/test_cli_optimize.py::test_the_committed_fixture_matches_this_cli`
   keeps the fixture from going stale.
2. **Whole-payload diff.** Running both with `--format json` and zeroing the
   timing field yields identical documents:

   ```text
   same keys: True
   duration only difference: True
   parameters identical: True
   status identical: True
   ```

   Text output differs only on the `duration_ms:` line (`Compare-Object` of the
   two files reported exactly those two lines).
3. **The Rust test suite** (11 tests) and the Python integration suite (19 tests)
   both assert the counts, the policy block, exit codes 1 and 2, `--output`,
   `--format text`, BOM tolerance, determinism and "too few reviews".

The fit is a real one (the corpus returns 3,247 training items and a vector that
differs from the defaults), not the small-corpus short circuit of
`docs/plans/optimizer-reference.md` §8.

## 5. Where the two front ends could not share logic

1. **Timestamp parsing.** Python uses `datetime.fromisoformat`; Rust uses
   `chrono` (RFC 3339, `%Y-%m-%dT%H:%M:%S%.f`, `%Y-%m-%dT%H:%M`, bare date). Both
   read a missing offset as UTC and both tolerate a UTF-8 BOM. The ordering they
   produce is the same; the accepted grammar is the same modulo exotic ISO forms
   Python accepts (`2026-01-01T09:00:00,5`, week dates) that a review export does
   not contain.
2. **The review-log tiebreak.** The adapter sorts by `(review_time, log.id)`, but
   the JSONL schema has no log UUID. Both CLIs break ties by file order, which is
   the only total order an export offers. Documented in both modules.
3. **The default weight vector.** Python has it as `f64`; `fsrs` exposes it as
   `f32`. The Rust CLI carries the `f64` literals so `previous_parameters` matches
   the Python output byte for byte rather than showing
   `0.21199999749660492` for `0.212`.
4. **Error prefix.** `fsrs_full_core::FsrsError` renders optimizer failures as
   `optimizer failed: …`; the Python adapter raises the sentence alone. The Rust
   CLI strips the prefix, so users see the same text from either binary.
5. **`compare` cannot use `py-fsrs` for the optimizer.** `py-fsrs 6.3.2` ships no
   optimizer (`dir(fsrs)` is `Card`, `ReviewLog`, `Scheduler`, `State`, `Rating`),
   so `compare` pairs the scheduler with `ReferencePyFsrsEngine` and the fit with
   `fsrs-rs-python 0.9.3` — the two references A2/A3 and A4 are actually measured
   against.
6. **`compare` imports are dynamic.** The A6 firewall forbids a literal
   `import fsrs` outside `adapters/fsrs`, and `compare` is a dev tool, so the
   module is imported *inside* `_cmd_compare` and the py-fsrs reference arrives
   through `ReferencePyFsrsEngine`. `import fsrs_core.cli.main` leaves `fsrs` out
   of `sys.modules` (asserted by a test).
7. **No shared CLI framework.** Python uses `argparse` (no new runtime
   dependency allowed); Rust uses `clap`. Flag names, defaults, JSON keys and text
   lines are kept identical by hand and pinned by the tests above.

## 6. Decisions worth recording

1. **`status` exits 0 below 400 reviews.** It is a report, and a fresh collection
   is not an error. `optimize` is where insufficient history becomes exit code 1.
   The `skip_reason` line uses the caller-side message.
2. **`optimize` never equates "optimized" with "changed".** A 400–1,000 review
   corpus can return the preset's vector unchanged (`fsrs 6.6.2` outlier
   filtering); nothing in the CLI warns about or rejects it. The status block
   reports policy; the parameter list reports the fit.
3. **`--output -` means stdout; the flag defaults to stdout.** `--output FILE`
   writes the same bytes it would print, newline-terminated.
4. **`card_id` is an integer.** Both front ends must group the file identically;
   accepting arbitrary strings would need a shared hash. Documented in the schema.
5. **`schedule` disables fuzzing** so its output is reproducible, and reports
   `at`, `elapsed_engine_days` and `retrievability` alongside the table.
6. **`selfcheck`'s expectations are literals from `py-fsrs 6.3.2`, compared by
   `struct.pack('<d', x)`.** It is a smoke test, not a gate: the gate is the
   frozen corpus in `tests/parity/`.

## 7. Gate evidence

```console
$ cargo fmt --all
(no output)

$ cargo clippy --workspace --all-targets -- -D warnings
Finished `dev` profile [unoptimized + debuginfo] target(s) in 7.21s

$ cargo test --workspace
fsrs-full-cli  tests/cli.rs        11 passed
fsrs-full-core unit tests          67 passed
fsrs-full-core ulp_probe            3 passed
fsrs-full-py                        0 passed
(doc-tests 0)

$ uv run maturin develop
🛠 Installed fsrs-full-0.2.0

$ uv run pytest
356 passed, 1 skipped in 54.94s

$ uv run mypy
Success: no issues found in 52 source files

$ uv run ruff check
All checks passed!
```

Test arithmetic: 337 before this phase; `+19` in
`tests/integration/test_cli_optimize.py`, `+11` Rust integration tests (not part
of pytest). The single skip is unchanged (the `--write-golden` regenerator).

Non-regression on the gates that matter:

* `tests/parity/test_scheduler_parity.py` — A2/A3 still green: 260,000 single
  reviews + 5,000 chains, 0 mismatches.
* `tests/parity/test_optimizer_parity.py` — A4 still green, bit-identical `f32`
  vectors on all four corpora.
* `tests/architecture/test_import_boundaries.py` — A6 still green with the two new
  `cli/` modules: only `adapters/fsrs` imports `fsrs` or `fsrs_core._native`.
* `tests/architecture/test_api_surface.py` — A5 untouched and green.
* `cargo tree -p fsrs-full-core -i fsrs` still resolves `fsrs v6.6.2`; the CLI
  does not depend on the `fsrs` crate at all.

## 8. Notes for Phase 6 and 7

1. Phase 6 should benchmark with `target/release/fsrs-full-cli` for the Rust
   numbers; `cargo run` adds build noise to a timing.
2. `docs/parity-report.md` can cite `fsrs-full compare` as a reproducible
   differential check on a real export, but the gate remains the frozen corpus.
3. Phase 7 should fold this README section into the full rewrite; the current
   README still describes the py-fsrs era elsewhere and says so.
4. Packaging note for the consumer app: the wheel ships the extension;
   a PyInstaller build needs `fsrs_core._native` collected explicitly. `compare`
   is the only command that needs dev dependencies and it is never imported at
   package import time.


---

## Orchestrator gate re-run (G5) - 2026-11-04T10:04:52-07:00

```
$ cargo fmt --all -- --check                             -> 0
$ cargo clippy --workspace --all-targets -- -D warnings  -> 0
$ cargo test --workspace            -> cli 11 + core 67 + ulp 3 passed
$ uv run maturin develop            -> Installed fsrs-full-0.2.0
$ uv run pytest -v                  -> 356 passed, 1 skipped in 66.40s
$ uv run mypy                       -> 52 files, clean
$ uv run ruff check                 -> All checks passed
```

### A9: both binaries agree on one input file

`tests/integration/fixtures/reviews_5000.jsonl`, compared field by field:

```
same keys: True  ['card_count','duration_ms','parameters','preset',
                  'previous_parameters','review_count','status']
  card_count:           equal 200
  duration_ms:          DIFFERS py=45 rs=27      <- wall clock, expected
  parameters:           len=21/21  bit_identical_f64=True
  preset:               equal None
  previous_parameters:  len=21/21  bit_identical_f64=True
  review_count:         equal 5000
  status:               equal
      can_optimize=True, card_count=200, is_due=True,
      next_due_at_review_count=400, recommended=True,
      review_count=5000, reviews_since_last=5000
```

`duration_ms` is the only difference, which is the correct answer. With 3,247 built
items this corpus trains for real, so the equality is not the defaults short circuit.

### Exit codes, verified by hand (not only by the suite)

```
$ fsrs-full optimize --logs <300 reviews>   -> 1
    fsrs-full: needs at least 400 reviews for this preset; found 300
$ fsrs-full status   --logs <300 reviews>   -> 0
    can_optimize: false      (a state, not a failure - correct)
$ fsrs-full optimize --logs <malformed>     -> 2
    fsrs-full: tmp_bad.jsonl: line 1: missing required field 'review_time'
$ <native module forced missing>            -> 3
    fsrs-full: the native extension is not built; run `uv run maturin develop`.
$ fsrs-full selfcheck                       -> 0   11/11 cases match py-fsrs 6.3.2
$ fsrs-full compare --against-reference     -> 0   scheduler 0 mismatches;
                                                     optimizer max |delta| = 0.0
```

The exit-3 check was done by injecting `sys.modules['fsrs_core._native'] = None` and
calling `main([...])` in-process, so the missing-extension path is proven rather than
assumed.

### Note on exit code 4

The implementation adds code `4` for "selfcheck/compare found a mismatch" beyond the
plan's 0/1/2/3. Accepted: those two commands are diagnostics whose entire purpose is
to report disagreement, and they need a distinct non-zero code that does not collide
with "insufficient history" or "invalid input". Documented in README and in the
phase report's exit-code table.

**Gate G5: PASS.** A9 satisfied. Advancing to Phase 6.
