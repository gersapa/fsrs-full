# Phase 3 — Optimizer port and status policy (gate G3)

Date: 2026-11-04
Phase prompt: `AGENTS.md` §8 S3.
Authoritative references: `AGENTS.md` §6 (traps T5, T6, T7), §13; and
`docs/plans/optimizer-reference.md` (§2 item construction, §4 error messages,
§5 due policy, §7 test expectations).

## 1. Crate pin — the gate that must pass first

```
$ cargo tree -p fsrs-full-core -i fsrs
fsrs v6.6.2
└── fsrs-full-core v0.2.0 (D:\OpenCode_GermanSP\fsrs_optimizer\crates\fsrs-full-core)
```

Exactly `fsrs v6.6.2`, the version bundled by `fsrs-rs-python 0.9.3`. Nothing
else resolved.

## 2. What was implemented

| File | Change |
|---|---|
| `crates/fsrs-full-core/src/review.rs` | `ReviewRecord` documented; `sort_key()` added so the `(review_time, log.id)` tiebreak is stated once. |
| `crates/fsrs-full-core/src/optimizer.rs` | `build_items`, `compute_parameters`, the three reference guards and `optimize_parameters` (+ 12 unit tests). |
| `crates/fsrs-full-core/src/policy.rs` | `optimization_status` with the reference's ordering (+ 11 unit tests). |
| `crates/fsrs-full-py/src/lib.rs` | `compute_parameters`, `build_items`, `optimization_status` wired; `optimizer_error` maps `FsrsError::Optimizer(msg)` to `ValueError(msg)` verbatim. |
| `src/fsrs_core/_native.pyi` | Optimizer stubs documented (signatures unchanged; scheduler stubs untouched). |
| `Cargo.toml` | `[profile.dev.package.fsrs] opt-level = 3` — see §6. |
| `tests/parity/test_optimizer_parity.py` | New, 194 tests. |
| `tests/unit/application/test_optimizer.py` | New, 6 tests (port of the app's `test_optimizer.py`). |

Item construction is a literal transcription of the reference loop (accumulate
across the card, append, emit a prefix snapshot when `delta_t > 0`, filter
`long_term_review_cnt() > 0`), with no sorting, dedupe or restructuring. The fit
calls the free function with `card_ids: None`, `progress: None`,
`training_config: None` and never seeds from a parameter vector (T6). Everything
stays `f32` until the PyO3 boundary, where `f64::from` widens losslessly (T5).

The three reference guards live in `optimizer::optimize_parameters`, which the
native `compute_parameters` calls, with the exact texts:

| Condition | Message (verbatim) |
|---|---|
| `< 400` reviews | `"<n> reviews; at least 400 are required"` |
| no item after filtering | `"no reviews span more than one study day, so no long-term fit is possible"` |
| result length ≠ 21 | `"optimizer returned <n> parameters, expected 21"` |

`review_count` is `sum(len(sequence))`, which is exactly the reference's
`len(logs)` because every log contributes one review.

## 3. Corpus table (gate G3)

Deterministic generator: `random.Random(seed)`, no wall clock; ratings skewed
Again 10% / Hard 15% / Good 60% / Easy 15%; gaps 0–60 days with a deliberate 35%
same-day cluster; each card's reviews are spread multinomially so
`long_term_review_cnt()` sees a range of shapes; the log list is shuffled so the
grouping/sorting path is exercised on both sides.

Comparison is `struct.pack('<f', value)` equality per parameter — no `approx`, no
epsilon.

| Corpus | Logs | Cards | Items | Max abs diff | Reference (ms) | Rust (ms) |
|---|---|---|---|---|---|---|
| `400x20` | 400 | 20 | 253 | **0.0** | 0.6 | 0.2 |
| `1000x40` | 1 000 | 40 | 622 | **0.0** | 1.4 | 0.4 |
| `5000x200` | 5 000 | 200 | 3 185 | **0.0** | 25.5 | 20.8 |
| `20000x500` | 20 000 | 500 | 12 656 | **0.0** | 193.9 | 168.8 |

Timings are one run each from the parity test (dev build with the profile override
from §6) and are appended verbatim to
`tests/parity/fixtures/optimizer_parity_report.json` for Phase 6; they vary by a
few per cent between runs. Both implementations train with the same crate, so the
ratio measures boundary cost only: the reference pays for constructing ~12 600
`FSRSItem` Python objects, the Rust path converts nested tuples directly.

Release build (`maturin develop --release`) gives the same zeros; timings there
were 0.4/0.8/23.7/163.8 ms native vs 0.9/3.0/30.5/206.9 ms reference.

## 4. Item-structure equality evidence

`test_item_construction_matches_reference[<corpus>]` asserts, for all four
corpora: same item count, identical `(rating, delta_t)` pairs for every item in
order, and an identical `long_term_review_cnt()` distribution. The reference
items are read back by parsing their `Debug` rendering, because
`fsrs_rs_python.FSRSReview` 0.9.3 exposes no getters; the parsed length is checked
against `len(item.reviews)` so a rendering change cannot pass silently.

Reference docstring example, native output:

```
build_items([[(3,0),(4,0),(3,1),(3,3)]])
-> [[(3, 0), (4, 0), (3, 1)],
    [(3, 0), (4, 0), (3, 1), (3, 3)]]     # long_term_review_cnt 1 and 2
```

Duplicate `(card_id, review_time)` pairs with different ratings order by `id`
(`test_same_timestamp_reviews_follow_the_log_id_order`), in both input orders.

## 5. Policy truth table

`is_due` reproduces the reference's single three-valued state, so the order of the
tests is part of the contract: `insufficient` first, then `last is None`, then
`count >= 2 * last && days >= 30`.

| `review_count` | last run | days since | `can_optimize` | `recommended` | `is_due` | state |
|---|---|---|---|---|---|---|
| 399 | none | – | false | false | **false** | insufficient |
| 400 | none | – | true | false | **true** | due |
| 999 | none | – | true | false | true | due |
| 1 000 | none | – | true | **true** | true | due |
| 1 001 | none | – | true | true | true | due |
| 300 | 100 | 365 | false | false | **false** | insufficient |
| 400 | 400 | 29 | true | false | false | waiting |
| 800 | 400 | 29 | true | false | false | waiting |
| 800 | 400 | 30 | true | false | **true** | due |
| 1 000 | 500 | 31 | true | false | true | due |
| 999 | 500 | 31 | true | false | **false** | waiting |
| 10 000 | 400 | – (unknown) | true | true | false | waiting |

`reviews_since_last` = `review_count - last` saturating (`review_count` when there
has never been a run); `next_due_at_review_count` = `2 * last` saturating
(400 when there has never been a run). Rust unit tests cover 399/400/401 and
999/1 000/1 001 exactly; the Python parity test re-derives the policy from
`docs/plans/optimizer-reference.md` §5 over 126 (count, last, age) combinations.

## 6. Finding: optimizer parity depends on the codegen profile

With `maturin develop` (dev profile, `opt-level = 0` for dependencies) the 5 000-
and 20 000-log corpora differed from `fsrs-rs-python` at indices 5, 10 and 18 by
one `f32` bit — e.g. `0.480701744556427` vs `0.4807017147541046`. Both paths were
individually deterministic across repeated calls in the same process, and the
item lists were identical, so the divergence was in the compiled trainer, not in
the port: LLVM contracts/vectorises the `fsrs` trainer's float expressions
differently at `opt-level = 0`, and a 5-epoch optimiser amplifies a 1-ulp
difference. `maturin develop --release` was bit-identical on all four corpora.

Resolution (no criterion weakened): the workspace now compiles the `fsrs`
dependency optimised even in the dev profile —

```toml
[profile.dev.package.fsrs]
opt-level = 3
```

After that change **both** profiles are bit-identical on every corpus, so the
gate command `uv run maturin develop` is meaningful. This affects only the
dependency; nothing hand-written here is float math, and the scheduler (f64, own
code) is unaffected — its parity suite still reports zero mismatches.

## 7. Gate evidence

```
$ cargo tree -p fsrs-full-core -i fsrs        # fsrs v6.6.2 (see §1)

$ cargo fmt --all -- --check                  # exit 0

$ cargo clippy --workspace --all-targets -- -D warnings
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 5.43s    # exit 0

$ cargo test -p fsrs-full-core
test result: ok. 67 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out  # lib
test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured              # ulp_probe bin
test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured                # doctests

$ uv run maturin develop
🛠 Installed fsrs-full-0.2.0

$ uv run pytest tests/parity/test_optimizer_parity.py -v
194 passed

$ uv run pytest tests/parity/test_scheduler_parity.py
16 passed, 1 skipped in 24.26s      # G2 non-regression: 0 mismatches

$ uv run pytest
300 passed, 1 skipped in 26.33s

$ uv run mypy
Success: no issues found in 44 source files

$ uv run ruff check
All checks passed!
```

Skipped test: the golden-fixture regenerator (`--write-golden`), as before Phase 3.
Frozen fixtures (`scheduler_golden.jsonl`, `scheduler_corpus.jsonl`,
`ulp_probe.csv`) were not touched.

## 8. Where my understanding of the reference had to be corrected

1. **`FSRSReview` has no getters in 0.9.3.** The item-structure comparison cannot
   read `review.rating`; only the `Debug` rendering carries the values, so the
   test parses it and cross-checks the parsed count against `len(item.reviews)`.
2. **`FSRS.compute_parameters` is an instance method**; calling it unbound on the
   class raises a descriptor error. The reference test path always goes through
   `FSRS(parameters=...).compute_parameters(items)`.
3. **`compute_parameters` short-circuits on small training sets.** With fewer than
   8 items it returns `DEFAULT_PARAMETERS`, and with fewer than 64 items it returns
   the initialised vector — no training, no error. That is why the "no long-term
   review" guard must live in the adapter (as it does in the reference) and not be
   left to the crate: an all-same-day corpus would otherwise yield a silent
   21-vector of defaults.
4. **`enable_short_term` is a real argument of the Python binding**
   (`compute_parameters(items, card_ids=None, enable_short_term=True,
   num_relearning_steps=None, training_config=None)`), so parity is asserted with
   the flag off as well as on.
5. **`prepare_training_data` reads `FSRS_NO_OUTLIER` from the environment.** Both
   paths run in the same process, so they agree; worth knowing before anyone moves
   the fit into a separate worker.


---

## Orchestrator gate re-run (G3) - 2026-11-04T01:48:38-07:00

Re-executed independently after the S3 subagent returned.

```
$ cargo tree -p fsrs-full-core -i fsrs
    fsrs v6.6.2
    └── fsrs-full-core v0.2.0
$ cargo fmt --all -- --check                  -> exit 0
$ cargo clippy --workspace --all-targets -- -D warnings  -> exit 0
$ cargo test -p fsrs-full-core                -> 67 lib + 3 bin, 0 failed
$ uv run maturin develop                      -> exit 0 (dev profile)
$ uv run pytest -v                            -> 302 passed, 1 skipped
$ uv run mypy                                 -> 44 files, clean
$ uv run ruff check                           -> clean
$ git -C fsrs-core / fsrs_cards status --short -> empty
```

### Optimizer bit-identity, re-measured (`scripts/verify_optimizer_parity.py`)

```
   400x20  logs=   400  cards= 20  bit_identical=True  max_abs_diff=0.0
  1000x40  logs=  1000  cards= 40  bit_identical=True  max_abs_diff=0.0
 5000x200  logs=  5000  cards=200  bit_identical=True  max_abs_diff=0.0
20000x500  logs= 20000  cards=500  bit_identical=True  max_abs_diff=0.0
```

Measured on the **dev** profile, which is what `maturin develop` produces; this is
the claim the `[profile.dev.package.fsrs] opt-level = 3` addition has to earn, and it
does.

### Thread-count invariance (new check, not in the S3 report)

`fsrs 6.6.2` pulls in `rayon`, so a parallel float reduction could in principle make
the fit depend on thread count. It does not. The combined f32 digest of all four
corpora is identical under `RAYON_NUM_THREADS` = 1, 2, 4, 8, 16 and unset:

```
COMBINED=9e6e314e569f1bf199aabd6d3f9d377f6b96f9e6e472050c872cdc6b08f98ead
```

### Vacuous-parity defect found in the S3 test, fixed

`fsrs 6.6.2` drops `(card, interval)` outliers before training
(`dataset.rs::prepare_training_data`) and returns `DEFAULT_PARAMETERS` verbatim when
fewer than 8 items survive (`training.rs` lines 337-354). On the 400- and 1 000-log
corpora that filter removes almost everything, so both sides return
`DEFAULT_PARAMETERS` unchanged. The bit-identity assertion held, but it was
comparing defaults to defaults - it would also have passed if our wrapper returned
the defaults unconditionally.

Two tests were added to close this (they strengthen the gate, they do not loosen it):

- `test_the_large_corpora_actually_train` - requires the 5 000- and 20 000-log
  corpora to differ from `DEFAULT_PARAMETERS`.
- `test_small_corpora_short_circuit_to_the_defaults_like_the_reference` - pins the
  reference's own short circuit so a future `fsrs` bump cannot change it silently.

Parity file now reports `196 passed` (was 194).

### Accepted deviation: `[profile.dev.package.fsrs] opt-level = 3`

Approved. The root cause is real and reproducible: at `opt-level = 0` the trainer's
float expressions are code-generated differently and the fit drifts by one f32 bit
at indices 5/10/18 on the 5 000/20 000 corpora. The change affects only the
dependency, is documented inline in `Cargo.toml`, and makes `maturin develop` and
`maturin develop --release` numerically identical, so the plain gate command in the
plan is the meaningful one. The scheduler's f64 parity is untouched (still 0
mismatches over 347,699 reviews).

**Gate G3: PASS.** A4 satisfied. Advancing to Phase 4.

### Product fact worth carrying into S4/S5/S7

Because of the outlier short circuit, an optimization run at 400-1 000 reviews can
legitimately return the preset's **existing defaults unchanged** - identically to
`fsrs-rs-python`, so parity is correct. The CLI and docs must therefore not equate
"optimization succeeded" with "the vector changed", and the status/can-optimize
threshold must stay a policy on review count rather than on whether training did
anything.
