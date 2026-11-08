# Future simulator: `srs-simulator`

**Status:** registered as a future reference; not vendored, not a dependency.

**Repository:** https://github.com/open-spaced-repetition/srs-simulator

## What it is

An extensible Python simulator for spaced repetition. Its architecture splits
four concerns:

- `MemoryModel` / environment — recall probability and memory-state evolution.
- `BehaviorModel` / user — turns hidden retrievability into observed ratings,
  can skip days, chooses first ratings.
- `CostModel` / workload — converts each review into a time cost.
- `Scheduler` — the algorithm under test; it receives only a restricted
  `CardView` projection, not the environment's hidden ground-truth state.

The simulator is therefore **scheduler-agnostic**: FSRS-6, FSRS-3, HLR, DASH,
SSP-MMC and fixed-interval schedulers can all be compared under the same
environment and behaviour model. It also ships retention-sweep and Pareto
experiments.

## Why it is relevant

`fsrs-full` currently has two forecast paths:

1. the schedule-accurate path (real `SchedulerEngine`, learning steps, study
   days, daily limits);
2. the upstream `fsrs 6.6.2` aggregate simulator (fast, statistical, no
   timezone/DST/step delays).

`srs-simulator` is the candidate for a third, more realistic path: a configurable
environment and behaviour model that can stress-test the scheduler against
assumptions the simple aggregate simulator cannot express.

## Decision

- Register the repository here and in `docs/simulation.md`.
- **Do not vendor it** and do not add it as a runtime dependency yet.
- Keep `SimulationEngine` as the port (`ports/simulation.py`) and
  `ForecastService` dependent only on that port.
- When it is adopted, implement an `SrsSimulatorEngine` adapter under
  `adapters/` and select it through the same `method`/engine choice. No service
  or DTO change should be required.
- Revisit when the project needs behaviour modelling (skipped days, dynamic
  costs) or cross-scheduler experiments that the FSRS aggregate simulator cannot
  represent.

## Constraints if adopted

- It is Python 3.13+ with PyTorch/LSTM components; `fsrs-full` currently targets
  Python 3.11+. A thin adapter may need a separate optional environment or a
  subprocess boundary.
- It must stay behind the simulation port so the core package never imports it
  from `application/`.
- Its results must be labelled with a distinct `method` and assumptions, exactly
  like the schedule and upstream paths.
