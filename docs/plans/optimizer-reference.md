# Optimizer reference behaviour (for S3)

Distilled from the read-only consumer app at the time Phase 3 was specified.
Sources, in order of authority:

- `D:\_Projects\fsrs_cards\apps\api\src\fsrs_cards_api\infrastructure\fsrs_adapter\optimizer.py` (the fit)
- `D:\_Projects\fsrs_cards\apps\api\src\fsrs_cards_api\modules\content\service.py`
  (`optimization_overview` ~line 2921, `optimize_preset` ~line 2970 — the policy)
- `D:\_Projects\fsrs_cards\apps\api\tests\unit\content\test_optimizer.py` (the expectations)

Anything here that contradicts `AGENTS.md` section 6 means `AGENTS.md` needs a fix,
not that the app is wrong.

## 1. Constants

```python
MIN_OPTIMIZATION_REVIEWS = 400
RECOMMENDED_OPTIMIZATION_REVIEWS = 1_000
```

## 2. Item construction — exact, no freedom

```python
by_card = defaultdict(list)
for log in logs:
    by_card[log.card_id].append(log)

items = []
for card_logs in by_card.values():
    card_logs.sort(key=lambda log: (log.review_time, log.id))
    reviews = []
    for log in card_logs:
        delta = log.elapsed_study_days
        reviews.append(FSRSReview(rating=int(log.rating), delta_t=delta))
        if delta > 0:
            items.append(FSRSItem(reviews=list(reviews)))
return [item for item in items if item.long_term_review_cnt() > 0]
```

Notes that a naive port gets wrong:

- `reviews` accumulates **across** the whole card; a snapshot is a prefix copy, so
  snapshots are cumulative and nested, not disjoint.
- A snapshot is emitted **after** appending the log whose `delta_t > 0`; the log
  itself is included.
- Card iteration order is insertion order of `defaultdict`, and card identity does
  not affect any individual item. Item order in the final list therefore varies with
  input order but the *values* of the fit do not — do not sort the item list if you
  want a bit-identical comparison against the reference path, which uses input order.
- `log.id` is the tiebreaker for identical `review_time`, so ordering is total.

## 3. The fit

```python
optimized = FSRS(parameters=list(current_parameters)).compute_parameters(items)
parameters = [float(value) for value in optimized]
if len(parameters) != 21:
    raise InsufficientReviewHistory(f"optimizer returned {len(parameters)} parameters, expected 21")
```

`current_parameters` is passed but **ignored**: `fsrs-rs-python` 0.9.3's
`compute_parameters` calls the free function `fsrs::compute_parameters`, which does
not seed from `self.parameters`. Reproduce that; do not "improve" it in either
direction.

## 4. Error messages — verbatim, these are contract

| Condition | Message |
|---|---|
| `len(logs) < 400` | `f"{len(logs)} reviews; at least {MIN_OPTIMIZATION_REVIEWS} are required"` |
| no items after filtering | `"no reviews span more than one study day, so no long-term fit is possible"` |
| returned length != 21 | `f"optimizer returned {len(parameters)} parameters, expected 21"` |

All three raise `InsufficientReviewHistory`. In FSRS Full this becomes
`InsufficientReviewHistory(ValidationError)` in `kernel/errors.py` with the same text.

The app's *service* layer additionally short-circuits before calling the adapter and
returns a `skipped` outcome with reason
`f"needs at least {MIN_OPTIMIZATION_REVIEWS} reviews for this preset; found {len(logs)}"`.
That is a caller-side message; the core service must raise, and the caller formats.
Keep both strings separate or S4 will produce a different reason text than the app.

## 5. Due / recommended policy

```python
if review_count < MIN_OPTIMIZATION_REVIEWS:
    state = "insufficient"
elif last is None:
    state = "due"
elif review_count >= last.review_count * 2 and (now - last.created_at).days >= 30:
    state = "due"
else:
    state = "waiting"

recommended = review_count >= RECOMMENDED_OPTIMIZATION_REVIEWS
```

- `insufficient` is evaluated **first**, so `due` is only reachable at `>= 400`.
- `(now - last.created_at).days` is `timedelta.days`, i.e. **floor** of
  `total_seconds / 86400`, not truncation. Same trap as T3.
- The doubling is on the count at the time of the *last* optimization, i.e.
  `2 * last.review_count`, inclusive (`>=`).
- `last` is the **latest** optimization row for the preset.
- `review_count` / `card_count` are counted for the **preset**, not the user.
- `recommended` is a separate flag, not a state.

Rust equivalents (`policy.rs`):

```rust
can_optimize          // review_count >= 400
recommended           // review_count >= 1_000
is_due                // last is None -> can_optimize, else days >= 30 && count >= 2*last
reviews_since_last    // review_count - last, saturating
next_due_at_review_count  // 2 * last, or MIN if no prior run
```

## 6. `PresetOptimizationOutcome` fields produced on success

`preset_id`, `status="optimized"`, `review_count` (all logs), `card_count`
(distinct `card_id`), `duration_ms = max(0, int((perf_counter() - started) * 1000))`,
`parameters` (the 21 floats), `previous_parameters`. The **caller** persists. The
core never writes a preset, never writes a due date, never reschedules a card.

## 7. Test expectations to mirror

From `test_optimizer.py`:

- `build_fsrs_items` on `[(0,0), (0,4), (1,1), (4,3)]` for one card yields **2** items,
  with `long_term_review_cnt()` **1** and **2**.
- 10 logs → raises `InsufficientReviewHistory`.
- 200 cards × 6 reviews `[(3,0),(3,1),(3,3),(2,7),(3,15),(4,30)]` → 21 params, all
  finite and `abs < 1e6`, `review_count == 1200`, `card_count == 200`.

## 8. `fsrs 6.6.2` silently returns the defaults on small corpora

Discovered while verifying gate G3. This is the **reference's** behaviour, so
reproducing it is correct — but callers must not be surprised by it.

`fsrs::compute_parameters` filters `(card, interval)` outliers out of the training set
(`dataset.rs::prepare_training_data`) and then:

| surviving training items | result |
|---|---|
| `< 8` | `DEFAULT_PARAMETERS` returned verbatim (`training.rs` ~line 337) |
| `== initialization set` or `< 64` | the initialized vector, i.e. default except `w[0..4]` (~line 351) |
| otherwise | a real fit |

Measured on the Phase 3 corpora:

| Corpus | items built | result |
|---|---|---|
| 400 logs, 20 cards | 253 | **defaults unchanged** |
| 1 000 logs, 40 cards | 622 | **defaults unchanged** |
| 5 000 logs, 200 cards | 3 185 | real fit |
| 20 000 logs, 500 cards | 12 656 | real fit |

Consequences:

- Parity tests on small corpora compare defaults to defaults and are therefore
  vacuous; `tests/parity/test_optimizer_parity.py` asserts the large corpora actually
  train, and pins the small-corpus short circuit.
- An optimization at 400–1 000 reviews can legitimately succeed while returning the
  preset's current vector unchanged. The CLI must not equate "optimized" with
  "changed", and `optimization_status` must remain a policy on review count.
- Setting the `FSRS_NO_OUTLIER` environment variable disables the outlier filter and
  makes even a 400-log corpus train. **Do not set it in production**: it changes the
  fit, and therefore breaks bit-identity with `fsrs-rs-python`'s default behaviour.

