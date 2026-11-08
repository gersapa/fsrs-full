# Parameter optimization

FSRS-6 has 21 weights. The defaults are a reasonable starting point for everyone and a
good fit for nobody. Optimization replaces them with values fitted to a specific
collection's review history.

## What it does and does not do

**Does:** read review history, build training items, fit 21 weights, return them.

**Does not:** write a preset, write a due date, reschedule a card, or decide whether you
should accept the result. Optimization is a pure computation over history. Applying the
vector — bumping `preset.parameters`, incrementing the preset version — is the caller's
job, and the caller can ignore or revert it.

That separation is deliberate. Fitting is expensive and occasionally surprising; making
it a pure function means it can be retried, A/B compared, or discarded without touching
card state.

## Thresholds

| Constant | Value | Meaning |
|---|---|---|
| `MIN_OPTIMIZATION_REVIEWS` | 400 | below this the fit is mostly noise, so it is refused |
| `RECOMMENDED_OPTIMIZATION_REVIEWS` | 1,000 | the UI should suggest a run |

These are policy on **review count**, not on whether training changed anything. See
"Small corpora" below for why that distinction matters.

## When a re-run is due

```text
if review_count < 400                  -> insufficient
elif no previous optimization          -> due
elif review_count >= 2 × last_run_count
     and days_since_last >= 30         -> due
else                                   -> waiting
```

`insufficient` is evaluated first, so `due` is unreachable below 400. The doubling
compares against the review count **at the time of the previous run**, not the count
that run was started with. `days_since_last` is `timedelta.days`, i.e. a floor of whole
days, so 29 days and 23 hours is 29, not 30.

`recommended` is an independent flag (`review_count >= 1,000`), not a state.

All counts are per **preset**, not per user: two presets with different parameters each
need their own 400 reviews.

## Item construction

This is where a reimplementation most easily diverges. The rule is exact:

```python
by_card = defaultdict(list)
for log in logs:
    by_card[log.card_id].append(log)

items = []
for card_logs in by_card.values():
    card_logs.sort(key=lambda log: (log.review_time, log.id))
    reviews = []
    for log in card_logs:
        reviews.append(FSRSReview(rating=int(log.rating),
                                  delta_t=log.elapsed_study_days))
        if log.elapsed_study_days > 0:
            items.append(FSRSItem(reviews=list(reviews)))
return [item for item in items if item.long_term_review_cnt() > 0]
```

Consequences a naive port gets wrong:

- **Snapshots are cumulative and nested**, not disjoint. `reviews` accumulates across
  the whole card and each snapshot is a prefix copy of it.
- **A snapshot is emitted after appending the review that closed the gap**, and that
  review is included in it.
- **Item order follows input order** (card insertion order). The fitted values do not
  depend on it, but a bit-for-bit comparison does.
- `log.id` is the tiebreaker for identical `review_time`, so one card reviewed twice in
  the same instant has a defined order.

Only snapshots with a positive long-term review count survive. That is what stops a
learning-only prefix from entering the fit.

## Why `current_parameters` does not influence the fit

`RustOptimizer.optimize(logs, current_parameters)` accepts the current vector and
**ignores it**. This is not an oversight and not a simplification.

`fsrs-rs-python 0.9.3` exposes `FSRS(parameters=...).compute_parameters(items)`, which
looks like it seeds the fit from the current vector. It does not: the method delegates
to the free function `fsrs::compute_parameters`, which has no parameter input at all.
The original app passed `current_parameters` for nothing.

`fsrs-full` reproduces that exactly rather than "fixing" it in either direction. If a
future `fsrs` version starts seeding from the input, that is an upstream behaviour
change, and the optimizer parity suite is the thing that will notice.

## Small corpora can return the starting vector

`fsrs 6.6.2` filters `(card, interval)` outliers out of the training set before
training, then gives up if too little survives:

| surviving training items | result |
|---|---|
| fewer than 8 | the default vector, unchanged |
| fewer than 64, or no train/init split | the initialized vector (default except `w[0..4]`) |
| otherwise | a real fit |

Measured on this package's own test corpora:

| Corpus | items built | result |
|---|---|---|
| 400 logs, 20 cards | 253 | defaults, unchanged |
| 1,000 logs, 40 cards | 622 | defaults, unchanged |
| 5,000 logs, 200 cards | 3,185 | real fit |
| 20,000 logs, 500 cards | 12,656 | real fit |

So **"optimized" does not mean "changed"**. A run at 400–1,000 reviews can succeed and
return exactly the vector you passed in. Do not treat that as an error, and do not gate
UI on "did the vector move" — gate it on the review count.

## Errors

Three conditions raise `InsufficientReviewHistory` (a `ValidationError`), with the
reference adapter's messages verbatim:

| Condition | Message |
|---|---|
| fewer than 400 logs | `"{n} reviews; at least 400 are required"` |
| no review spans more than one study day | `"no reviews span more than one study day, so no long-term fit is possible"` |
| the fit did not return 21 values | `"optimizer returned {n} parameters, expected 21"` |

The CLI's caller-side skip reason is a different string —
`"needs at least 400 reviews for this preset; found {n}"` — and belongs to the command,
not the library.

## Using it

```python
from fsrs_core.adapters.fsrs.optimizer import RustOptimizer
from fsrs_core.application.optimizer_service import OptimizerService

service = OptimizerService(RustOptimizer())

status = service.status(logs, last_optimized_at_review_count=None, days_since_last=None)
if status.is_due and status.can_optimize:
    fit = service.fit(logs, preset.scheduler.parameters)
    # caller decides:
    preset = replace(preset, scheduler=replace(preset.scheduler,
                                               parameters=fit.parameters))
```

Or from a review export:

```console
$ fsrs-full status   --logs reviews.jsonl
$ fsrs-full optimize --logs reviews.jsonl --format json --output next.json
```

## Synthetic histories

When there is no real corpus yet, or you want a reproducible regression case, the
forecast side can generate one:

```console
$ fsrs-full synthetic-history --cards 500 --horizon 365 --seed 42 \
    --format jsonl --output history.jsonl
$ fsrs-full optimize --logs history.jsonl
$ fsrs-full synthetic-history --cards 30 --horizon 60 --validate-optimizer
```

The history uses the same scheduler as production, so it includes learning steps,
daily limits and study-day boundaries. `--validate-optimizer` exits 1 when the
generated corpus is below the 400-review threshold. Nothing is persisted and the
optimizer semantics are unchanged.

## Precision

The scheduler is f64 because it mirrors `py-fsrs`. The optimizer is f32 because it
mirrors `fsrs-rs-python`, whose bindings are `Vec<f32>`. The two precisions are never
unified. Parameters are widened f32 → f64 when crossing into Python, which is lossless,
so the vector you receive is exactly the vector that was fitted.

One build note: the `fsrs` dependency is compiled at `opt-level = 3` even in a dev
build (see the workspace `Cargo.toml`). At `opt-level = 0` LLVM codegens the trainer's
float expressions differently and the fit drifts by one ulp per affected weight, which
would break bit-identity with the reference for no benefit.
