# Software Development Lifecycle Governance

- **Status:** Active process authority for this repository. Adopted 2026-11-07. Changes to
  this document require the project owner's approval.
- **Applies to:** every human contributor, AI coding agent, bounded change, test, parity
  fixture, release, and subsequent modification of this repository.
- **Method:** structured SDLC governance combined with risk-based maintenance, bounded
  changes, evidence gates, deterministic verification, and controlled releases.
- **Provenance:** adapted from the generic SDLC governance brief used by the `fsrs_cards`
  product. The source is a guide for professional process, not authority over this
  repository and not a statement of what this repository does. Material that does not
  apply here — React/Tauri, FastAPI/HTTP, SQLite/PostgreSQL, deployment, multi-user
  authentication, a product brief, an initialization report, an ADR tree, a slice
  roadmap, pnpm/Playwright, and `CLAUDE.md` — is explicitly replaced or marked
  non-applicable in Appendix E.
- **Lifecycle stage:** `fsrs-full` 0.4.0 is in progress on the locally packaged
  0.2.0 baseline. This document governs maintenance and controlled enhancement from
  that baseline; it does not authorize a greenfield rebuild.

## 0. Purpose and document model

This document governs **how work is managed**. It does not restate the FSRS-6 formulas,
the optimizer's item construction, the Python API, or the CLI contract. Those remain in
separate authorities.

This repository uses three layers:

1. **Process (this document)** — gates, roles, evidence, change control, release policy.
2. **Technical authority** — `docs/architecture.md`, `docs/optimization.md`,
   `docs/parity-report.md`, and `docs/db-contract.md`.
3. **Evidence and history** — `docs/plans/progress/phase-0.md` … `phase-7.md`,
   `docs/plans/api-surface.json`, `docs/plans/a10-baseline.json`, and
   `benchmarks/results/`.

There is no product-brief layer. `README.md` is the product framing; `AGENTS.md` is the
agent/developer entry point. There is no `CLAUDE.md`, no `docs/README.md` index, no
`docs/product/`, no `docs/decisions/` ADR tree, and no `docs/tasks/` roadmap. Do not
create empty placeholders for them.

Authority is layered, not duplicated:

| Layer | Authority | How it changes |
|---|---|---|
| Behavior, invariants, commands, acceptance | `AGENTS.md` | Edit when a command, invariant, or acceptance criterion changes. |
| Product framing, install, CLI, migration | `README.md` | Update with user-visible behavior and commands. |
| Current technical design | `docs/architecture.md` | Update whenever a contract, boundary, or invariant changes. |
| Optimizer semantics | `docs/optimization.md` | Update on any optimizer behavior, threshold, or error-message change. |
| Parity evidence and benchmark method | `docs/parity-report.md` | Append dated evidence; never rewrite historical measurements. |
| Persistence contract | `docs/db-contract.md` | Coordinate with the DB repository; bump `CONTRACT_VERSION` on port changes. |
| Public API surface | `docs/plans/api-surface.json` and `tests/architecture/test_api_surface.py` | Regenerate deliberately; never hand-edit to match a drift. |
| A10 baseline | `docs/plans/a10-baseline.json` and `scripts/check_a10.py` | Owner approval; the check is local-only. |
| Build history | `docs/plans/progress/phase-0.md` … `phase-7.md` | Historical and non-normative; append new reports, do not rewrite. |
| Version | `Cargo.toml` `[workspace.package]`, `pyproject.toml`, `src/fsrs_core/__init__.py` | Change all three together. |
| Process | this document | Owner approval. |
| Change records | `docs/plans/changes/CHANGE-NN.md` | CHANGE-01 is the first record; accepted records are historical. |
| Documentation navigation | `README.md` Docs section and `AGENTS.md` file map | Add, move, or delete a document and update both. |

Conflict rule: if two authorities disagree, **stop and record the conflict** in the active
change record and the risk register. Resolve it by updating the lower authority or by an
owner decision. Never silently choose one side.

All paths in this document are repository-relative, and all commands run from the
repository root. No sibling repository's governance document is authority here.

## 1. Mission and engineering objectives

The goal is not merely a package that imports. It is a reproducible, testable,
maintainable library whose FSRS-6 scheduling and optimization behavior is provably
faithful to the references and can be extended without breaking consumers.

All decisions support these objectives:

1. **Correctness** — behavior matches the specified FSRS-6 reference and the documented
   optimizer reference.
2. **Parity** — floating-point results are compared by bit pattern, never by tolerance.
3. **Maintainability** — modules are understandable, documented, and independently
   modifiable.
4. **Modularity** — the Rust core, Python shell, native boundary, and CLI stay separated
   by typed interfaces.
5. **Extensibility** — new capabilities do not require a foundation rewrite or a consumer
   breaking change.
6. **Portability** — the Python wheel is `abi3-py311`; platform support is claimed only
   after it is built and smoke-tested.
7. **Reproducibility** — locks are committed, seeds are fixed, fixtures are generated by
   the reference engine, and benchmarks use a release build.
8. **Verifiability** — no change is complete without observed command output and
   acceptance evidence.
9. **Performance** — the scheduler speed win is preserved; the optimizer stays at parity
   and never requires torch.
10. **Security and supply-chain integrity** — pinned dependencies, minimal runtime
    dependencies, and no network, secrets, or telemetry in the library.

### 1.1 Scope guardrails

- This repository is a **library**, not an application. It contains no UI, HTTP server,
  database, authentication, deployment, synchronization, telemetry, or AI features.
- All FSRS-6 math lives in Rust. Python keeps calendar/study-day arithmetic, DTOs,
  services, ports, persistence contracts, and `parameters_hash`. No `datetime`, timezone,
  or UUID crosses into Rust.
- Distribution `fsrs-full`, import package `fsrs_core`, native module
  `fsrs_core._native`. It is a drop-in replacement for the Python `fsrs-core` package:
  the 45-symbol, 21-module public surface is preserved.
- `fsrs-core` (Python) is a **read-only behavioral reference** and the source of the
  unmodified A1 test baseline. It is never edited from this repository and never imported
  at runtime.
- `fsrs_cards`, `learning-app`, and `exam_revision` are **consumers**. Never import or
  copy them; consumer migration guidance belongs in `README.md`.
- `py-fsrs` 6.3.2 and `fsrs-rs-python` 0.9.3 are **dev-only parity references**. Neither
  is a runtime dependency.
- The `fsrs` crate pin is exact: `fsrs = "=6.6.2"`. A caret range is a regression because
  a routine `cargo update` could alter optimizer output.
- Reference quirks are reproduced on purpose. "Fixing" a documented quirk is a parity
  regression, not an improvement.
- Do not introduce microservices, distributed services, background workers, or a new
  runtime dependency without a demonstrated need and an owner-approved change record.

## 2. Discovery and audit

Before starting a bounded change or a release:

- Read `AGENTS.md`, this document, `README.md`, `docs/architecture.md`,
  `docs/optimization.md`, `docs/parity-report.md`, the latest change/phase record, and the
  documents routed by the affected area.
- Inspect the repository state: `git status`, `git log`, both lockfiles, the public API
  snapshot, the presence of parity fixtures, and the affected modules.
- Establish the baseline: `uv run pytest`, `cargo test --workspace`, and — only when the
  change affects behavior or performance — the parity and benchmark evidence.
- Check that the gitignored parity fixtures exist before relying on parity evidence. If
  they are absent, regenerate them through the reference engine or record the gap; do not
  pretend the evidence exists.
- Distinguish **verified facts**, **assumptions**, and **proposals**. Record them in the
  change record.
- Preserve working behavior unless a documented change is approved.

There is no initialization report. The dated build record is
`docs/plans/progress/phase-0.md` … `phase-7.md`; it records what was verified during the
build, not a permanent requirement. Re-audit at each release, upstream bump, platform
addition, public-API change, or fixture loss.

## 3. Requirements engineering

### 3.1 Requirement shape

Every significant requirement states:

- **What** — expected behavior.
- **Why** — user benefit or technical necessity.
- **Who** — affected consumer, module, or platform.
- **When** — triggering conditions and states.
- **Where** — module, interface, or boundary.
- **How** — expected interactions and observable results, without over-specifying
  implementation.
- **Exceptions** — error conditions, boundaries, and alternative flows.
- **Acceptance** — objective criteria proving success.

### 3.2 Identifiers and traceability

Use stable identifiers:

```text
REQ-<AREA>-NNN     functional requirement (e.g. REQ-PAR-004)
NFR-<AREA>-NNN     nonfunctional requirement (e.g. NFR-PERF-001)
CHANGE-NN          bounded change record
R-NN               risk
GAP-NN             confirmed gap or missing requirement
```

Functional areas: `API`, `SCHED`, `OPT`, `NATIVE`, `CLI`, `DB`, `PAR`.
Nonfunctional areas: `PERF`, `COMPAT`, `REL`, `SEC`, `MAINT`.

`A1`–`A10` and `G0`–`G6` are historical acceptance criteria and build gates. They are
immutable and must not be reused for new work. `ADR-NNNN` and `SLICE-NN` are not used
here because there is no ADR tree and no vertical-slice roadmap.

Traceability runs requirement → change record → test or command → evidence. New work adds
IDs and acceptance criteria at creation. Backfilling IDs for existing behavior is tracked
debt and does not block a change.

### 3.3 Prioritization

- **P0** — parity, correctness, security, data integrity.
- **P1** — consumer compatibility, release readiness.
- **P2** — performance, documentation, maintainability.
- **P3** — future enhancements.

### 3.4 Scope control

- AI agents may propose requirements but must not silently redefine scope.
- A change that alters user-visible behavior, the public API, parity, or platform support
  needs an explicit change record and, where consequential, owner approval.
- Do not expand scope while implementing an unrelated change.

## 4. Public API and consumer contract design

This repository has no UI. Its design surface is the Python API, the native ABI, the CLI,
and the persistence contract.

- **Public API:** the 45 consumer symbols across 21 modules remain enumerated by
  `docs/plans/api-surface.json` and enforced by
  `tests/architecture/test_api_surface.py`; additive symbols such as `PlanningMath`
  are allowed. Anything outside that surface is internal.
- **Native contract:** `fsrs_core._native` exposes seven scheduling/optimizer
  functions, three planning-math functions, four simulation functions, the
  `NativeScheduler` handle and `__version__`.
  `src/fsrs_core/_native.pyi` is hand-written and documents units, including
  microseconds and simulation day indices.
- **Import compatibility:** `PyFsrsEngine` remains the public scheduler name. The old
  `py-fsrs` implementation lives in `adapters/fsrs/reference_engine.py` and is used only
  by parity tests.
- **Error contract:** documented exception types and messages, and CLI exit codes 0–4.
  Native or storage exceptions must not leak through the public surface.
- **Persistence contract:** a separate DB module implements `docs/db-contract.md`. This
  repository owns the ports and `run_store_contract`, not schema, SQL, migrations, or
  storage.
- **Consumer compatibility:** consumers depend on the published package and its documented
  migration notes. They are never imported here.
- **Change policy:** additive changes are preferred. Removal or rename requires
  deprecation for at least one minor release, migration guidance, and a major-class
  change. Regenerate `api-surface.json` only as a deliberate API change.
- **Cross-platform behavior:** line endings, path handling, and PowerShell behavior are
  part of acceptance where they affect users or fixtures.

## 5. Architecture and technical design

### 5.1 Architecture of record

```text
consumer application (owns database, HTTP, UI)
        │  imports fsrs_core
        ▼
src/fsrs_core/   kernel → domain → ports → application → adapters/fsrs
        │                                                   │
        │                                                   ├─ PyO3 fsrs_core._native (14 functions + NativeScheduler)
        │                                                   ▼
        │                                         crates/fsrs-full-core (pure Rust)
        │                                                   │
        │                                         fsrs = "=6.6.2"
        │
        └─ fsrs-full (Python CLI) and fsrs-full-cli (Rust binary) ──► core

dev-only references: py-fsrs 6.3.2 (scheduler), fsrs-rs-python 0.9.3 (optimizer)
```

### 5.2 Invariants

These are governance-level rules, not suggestions. They are also stated in `AGENTS.md`
§1 and enforced by tests.

| # | Invariant |
|---|---|
| 1 | Bit-exact parity: scheduler floats by `struct.pack("<d", x)`, optimizer parameters by `struct.pack("<f", x)`. No tolerance anywhere. |
| 2 | The `fsrs` crate pin is exact: `fsrs = "=6.6.2"`. |
| 3 | f64 for the scheduler, f32 for the optimizer. Never unify; widen f32 to f64 only on the way to Python. |
| 4 | Round half to even: `f64::round_ties_even()`. Never `round()`, never `as i64`. |
| 5 | `E.powf(x)`, not `.exp()`; the ULP probe enforces zero difference against Python's `math.e ** x`. |
| 6 | No `datetime`, timezone, or UUID in Rust. Elapsed days arrive as an `i64`. |
| 7 | `import fsrs_core` must not import `fsrs` (py-fsrs), enforced statically and in a fresh interpreter. |
| 8 | Optimization never reschedules and never persists; it returns 21 floats. |
| 9 | Only `adapters/fsrs/` may import `fsrs_core._native` or `fsrs`. |

### 5.3 Rules

- Keep `kernel` and `domain` on the standard library. `application` depends on `ports`
  and never on adapters. Only `adapters/fsrs` imports the native module or py-fsrs.
- Modules communicate through typed interfaces, never by reading another module's
  internals or tables.
- Do not introduce microservices, distributed services, background workers, or premature
  abstractions.
- Do not replace a functioning module merely because another approach is easier to
  generate.
- Record significant decisions in the technical documents and the change record. There is
  no ADR tree; if one is ever needed, create `docs/decisions/` with its first accepted
  decision, not as an empty folder.

### 5.4 Upstream and sibling policy

- This repository **is** `fsrs-full`; it is not a consumer of itself.
- `fsrs-core` (Python) is a read-only behavioral reference. Never edit it from here.
- `fsrs` crate bump gate:
  1. Change the exact pin deliberately.
  2. `cargo tree -p fsrs-full-core -i fsrs` must show a single version.
  3. `uv run pytest tests/parity/test_optimizer_parity.py` must stay bit-identical.
  4. Re-run the optimizer benchmark; both paths share the training loop, so read the
     ratio with the documented noise band.
- py-fsrs reference gate: the scheduler is a port, not a dependency.
  1. Diff `scheduler.py` against 6.3.2.
  2. Port any change by hand.
  3. Regenerate the golden corpus with `--write-golden`, using
     `ReferencePyFsrsEngine` so the fixture keeps being produced by the reference.
  4. `uv run pytest tests/parity -v` must show zero mismatches.
  5. Re-run `tests/architecture/test_import_boundaries.py`.
- Never bump either upstream without a green parity run. Never vendor, fork, or patch a
  reference.

## 6. Planning, change decomposition, and records

Organize work as:

```text
Maintenance stream → CHANGE-NN → Task → Subtask
```

There are no vertical slices: this library has no UI or persistence layer to slice
through. A bounded change is the unit of delivery.

### 6.1 Change classes

| Class | Meaning |
|---|---|
| **P — patch** | Compatible fix; no public-API or parity change. |
| **E — enhancement/minor** | Additive, backward-compatible API, CLI, or capability. |
| **M — major** | Removal, rename, or behavior change requiring migration. |
| **X — parity-affecting** | Any change to math, rounding, upstream pin, adapter, native ABI, or fixture generation. X combines with P/E/M. |

An X change requires owner approval, a full parity run, golden regeneration if reference
behavior changed, and a benchmark re-read.

### 6.2 Change records

Records live at `docs/plans/changes/CHANGE-NN.md`. The directory exists and
`CHANGE-01` is the first entry. Do not commit placeholders or empty folders.

Every record states:

- Identifier, status, and date.
- Objective and rationale.
- Requirement IDs and change class.
- Dependencies and prerequisites.
- Affected modules and interfaces.
- In scope and out of scope.
- Acceptance criteria.
- Tests and the exact verification commands.
- Documentation updates.
- Evidence (observed command output, benchmark or parity files).
- Risks and limitations.
- Owner approval and links to commits.

Lifecycle: proposed → approved → in progress → verified → closed or superseded. Accepted
records are historical; supersede them rather than rewriting them.

Do not invent delivery dates. Historical phases 0–7 are the completed build record; there
is no living roadmap file.

## 7. Implementation and AI-agent operating rules

For every task:

1. Read the relevant specifications and inspect the existing implementation.
2. Confirm dependencies, interfaces, and affected areas.
3. Identify assumptions and unresolved decisions.
4. Define or update verification criteria.
5. Implement the smallest coherent change.
6. Add or update automated tests.
7. Run the relevant checks.
8. Review for regressions, security, performance, and maintainability.
9. Update documentation and the change record.
10. Provide a factual completion report.

Mandatory rules:

- Never assume an uninspected component is missing. Search first.
- Never weaken a parity test, add a float tolerance, or hand-edit a frozen fixture.
- Regenerate scheduler fixtures only through `ReferencePyFsrsEngine`.
- Never bump `fsrs` or the py-fsrs reference without the parity gate.
- Never "fix" a documented reference quirk.
- Never import a consumer or copy consumer code.
- Only `adapters/fsrs/` may import `fsrs_core._native` or `fsrs`.
- Never move FSRS math into Python or put `datetime`, timezone, or UUID in Rust.
- Never change the public surface without updating `api-surface.json` and the semver plan.
- Never replace a functioning module because an alternative is easier to generate.
- Avoid unrelated refactoring during a change.
- Do not claim tests passed, parity held, or benchmarks ran unless the exact command was
  executed and its output observed.
- Never fabricate test output, implementation status, or performance results.
- Disclose incomplete work, skipped tests, missing fixtures, platform gaps, and unresolved
  issues explicitly.
- Ask for an owner decision when alternatives materially change API compatibility, parity,
  security, platform support, or release scope. For low-risk reversible choices, follow
  the existing conventions and record the assumption.
- One bounded change at a time. Report evidence and pause for owner review before starting
  the next change.

## 8. Testing and quality assurance

Testing operates throughout the lifecycle. Apply risk-based levels; not every change needs
every category.

| Category | Purpose | This repository |
|---|---|---|
| Rust unit | FSRS formulas, state machine, optimizer, policy | module tests in `crates/fsrs-full-core` |
| Rust CLI integration | batch binary contract | `crates/fsrs-full-cli/tests/cli.rs` |
| Native ULP probe | `E.powf` bit equality with Python | `ulp_probe.rs`, committed `tests/parity/fixtures/ulp_probe.csv` |
| Python unit | services, policies, domain, adapters | `tests/unit` |
| Contract | persistence ports | `tests/contract`, `run_store_contract` |
| Integration | Python CLI and cross-language fixtures | `tests/integration` |
| Architecture | import firewall and public API | `tests/architecture` |
| Parity — scheduler | frozen reference corpus | `tests/parity/test_scheduler_parity.py` |
| Parity — independent | second seed and generator | `tests/parity/test_independent_differential.py` |
| Parity — optimizer | bit-identical f32 vectors | `tests/parity/test_optimizer_parity.py` |
| Adversarial | boundaries, ties, malformed inputs | `tests/parity/test_adversarial_*.py` |
| Performance | scheduler ratio, optimizer parity | `benchmarks/bench_*.py` |
| Acceptance | A1–A10 | parity report and test suites |
| Security / compatibility | input validation, platform matrix | partial; no scanner yet |

Critical areas that must stay deterministic:

- FSRS formulas and state transitions.
- The f64/f32 boundary and parameter widening.
- Round-half-to-even and microsecond arithmetic.
- `E.powf` rather than `.exp()`.
- Study-day, timezone, and DST behavior in Python.
- Optimizer thresholds, item construction, and due policy.
- Fixture provenance and the reproduced reference quirks.
- The public API surface.

Rules:

- Tests accompany code in the same change.
- Every confirmed bug receives a regression test when practical.
- Use fixed seeds and deterministic clocks; never depend on wall-clock flakiness.
- Large parity fixtures stay gitignored except `ulp_probe.csv`. Never commit the ~278 MB
  golden corpus or the ~139 MB case corpus.
- Regenerate the scheduler golden only through `ReferencePyFsrsEngine`. A self-referential
  corpus proves nothing.
- Never weaken the parity suite. A one-ULP difference is a defect, not noise.
- Run benchmarks only on a release build; the debug extension measures ~1.79× and is not
  evidence. Use `--repeat 25` for the optimizer because this hardware's noise band is
  about ±20%.
- A release cannot proceed with a failing parity run, an unresolved critical defect, or an
  unverified platform claim.
- Test counts (455 Python passes and 1 skipped, 81 Rust tests at the 0.2.0 baseline) are
  evidence snapshots, not contracts.

## 9. CI/CD, environments, and release management

### 9.1 Environments

| Environment | Purpose |
|---|---|
| Development | Local Windows-first build, Python 3.11, `uv`, maturin, Rust 1.97.0. |
| CI | GitHub Actions on Ubuntu, Windows, and macOS; lint, tests, parity, artifacts. |
| Staging / production | **Not applicable.** This is a library; consumers own deployment. |

### 9.2 Committed CI gate

`.github/workflows/ci.yml` defines the gate. It triggers on push and pull request to
`master` and `main`, plus manual dispatch.

| Job | Runner | Gate |
|---|---|---|
| lint | Ubuntu, Python 3.11 | `ruff`, `mypy`, `cargo fmt --check`, `cargo clippy -D warnings`, version consistency |
| test | Ubuntu 3.11/3.13, Windows 3.11, macOS 3.11 | `pytest --ignore=tests/parity`, `cargo test --workspace` |
| parity | Ubuntu and Windows, Python 3.11 | regenerate the reference golden, then `pytest tests/parity -v` |
| build | Ubuntu, Windows, macOS | `uv build`, clean-environment wheel smoke, standalone CLI build, artifact upload |

The parity job regenerates the reference corpus because the large fixtures are
gitignored. Regeneration runs through `ReferencePyFsrsEngine`, then the Rust engine is
compared against it with zero tolerance. This preserves reference provenance without
committing hundreds of megabytes.

`scripts/check_a10.py` is **local-only**: it inspects machine-specific sibling paths.
Do not run it in CI.

The workflow is committed with this document but is **unproven until the first green
run**. Until that run is observed, the local gate in Appendix A remains authoritative;
do not claim CI is established.

### 9.3 Branch and merge control

- Protect `master` or the remote default branch with required status checks once CI is
  proven.
- Do not merge with failing required checks.
- Keep changes reviewable; do not mix unrelated refactors.
- No direct pushes to a protected release branch once protection is enabled.

### 9.4 Release pipeline

1. Validate the working tree, version state, and dependency locks.
2. Execute the full local gate and the CI gate.
3. Run the parity contract with zero mismatches.
4. Run release-build benchmarks when performance is in scope.
5. Build reproducible artifacts with `uv build`.
6. Audit the sdist and wheel contents.
7. Install the wheel in a clean environment and smoke-test it.
8. Write release notes and known limitations.
9. Tag the release and publish the approved artifacts.
10. Verify the published artifact from a clean environment.

### 9.5 Release checklist

- [ ] The working tree is clean except for intended release files.
- [ ] The version is identical in `Cargo.toml`, `pyproject.toml`, and
      `src/fsrs_core/__init__.py`.
- [ ] Release notes are written; create `CHANGELOG.md` before the first published release.
- [ ] `uv sync --all-groups` and `uv run maturin develop --release` succeed.
- [ ] The full Appendix A gate passes, with observed output recorded.
- [ ] `uv run pytest tests/parity -v` shows zero mismatches.
- [ ] `cargo tree -p fsrs-full-core -i fsrs` shows exactly one version.
- [ ] A7 scheduler is at least 2.0× on the release build.
- [ ] A8 optimizer median is at least 0.95×, no torch is installed or imported, and the
      benchmark JSON is archived.
- [ ] `uv build` produces both a wheel and an sdist.
- [ ] The sdist contains no `target/`, `.venv/`, caches, large fixtures, or `_native.pdb`.
- [ ] The wheel installs in a clean environment; `import fsrs_core` does not import
      `fsrs`; `fsrs-full --help` and `fsrs-full selfcheck` succeed.
- [ ] Wheel tags are correct for `cp311-abi3` and the built platform.
- [ ] Linux and macOS wheels are built and smoke-tested, or the release notes state that
      only Windows evidence exists.
- [ ] Documentation is updated and the risk register is reviewed.
- [ ] The tag and artifact checksums are published.
- [ ] Post-release installation from the published channel is verified.

Use semantic versioning. **Status vocabulary is not interchangeable:** implemented,
tested, integrated, release-ready, and released are distinct states.

## 10. Security, privacy, and supply-chain protection

- This is a local library: no server, no network calls, no authentication, no multi-user
  data, no telemetry, and no secrets in the repository.
- Threat model: supply-chain compromise of `fsrs`, PyO3, or maturin; untrusted CLI
  JSONL/CSV input; native-extension packaging and platform tags; accidental consumer
  coupling.
- Pin the `fsrs` crate exactly. Keep `Cargo.lock` and `uv.lock` committed. Review every
  dependency change for behavior, security, and license implications.
- Do not add a dependency for a problem the standard library or an existing package
  solves.
- Treat CLI input as untrusted: validate it, return exit code 2 for invalid input, never
  `eval`, and never log user review data.
- The wheel is `abi3-py311`. Consumers using PyInstaller must collect
  `fsrs_core._native` explicitly; document that limitation.
- No automated vulnerability or license scanning is configured yet. Dependency review is
  manual and is recorded as a gap.
- The repository currently contains no `unsafe` Rust. Any addition requires written
  justification and review.
- Persistence and user-data privacy belong to the consumer and the separate DB module;
  this repository persists nothing.
- Report security issues privately to the owner. Do not commit exploit details or
  credentials.

## 11. Documentation and knowledge management

### 11.1 Canonical documents

| Document | Purpose |
|---|---|
| `README.md` | Product framing, install, quick start, CLI, migration, performance summary. |
| `AGENTS.md` | Agent/developer entry point: invariants, commands, A1–A10, quirks, file map, upstream sync. |
| `docs/SDLC-GOVERNANCE.md` | Process authority (this document). |
| `docs/architecture.md` | Layering, Rust/Python boundary, parity contract, study days, review/queue flow. |
| `docs/optimization.md` | Optimizer thresholds, due rule, item construction, errors, precision. |
| `docs/parity-report.md` | What was verified against what, corpora, benchmarks, limitations. |
| `docs/db-contract.md` | Ports and contract the separate DB module implements. |
| `docs/plans/optimizer-reference.md` | Distilled optimizer reference behavior. |
| `docs/plans/api-surface.json` | 45-symbol public API snapshot used by the architecture test. |
| `docs/plans/a10-baseline.json` | Reference-repository snapshot for the local A10 check. |
| `docs/plans/progress/phase-0.md` … `phase-7.md` | Historical build record and gate evidence. |
| `benchmarks/results/` | Archived scheduler and optimizer measurements. |
| `src/fsrs_core/_native.pyi` | Hand-written native contract with units. |
| `docs/plans/changes/CHANGE-NN.md` | Bounded-change records; `CHANGE-01` is the first. |

### 11.2 Rules

- `AGENTS.md` owns commands and invariants; `README.md` owns user-facing framing; this
  document owns process. Do not duplicate the same rule across all three.
- Specifications are authoritative for intended behavior; code and executable tests are
  evidence of implemented behavior.
- Documentation changes with the code and with contract changes.
- Keep a traceable relationship between requirements, implementation, tests, and evidence.
- Record unresolved questions and assumptions explicitly.
- Preserve historical material. Phase reports and benchmark JSON are evidence; mark them
  historical rather than rewriting them.
- There is no `docs/README.md` index. Navigation is the `README.md` Docs section and the
  `AGENTS.md` file map; this document is linked from both. Do not claim a complete index.
- There is no ADR tree. Decisions live in the technical documents, phase reports, and
  change records. Do not create empty `docs/decisions/` folders.
- Known stale text is a defect: the optimizer-deferred sentence and legacy package
  names in `docs/db-contract.md` were corrected on 2026-11-07 (GAP-005). Some historical phase
  reports still cite removed `AGENTS.md` sections (GAP-006); those reports are evidence and are
  not rewritten. Fix stale current text in the change that touches it.
- Documentation freshness: when a change alters a command, schema, contract, invariant,
  version, or API, update the affected document in the same change.
- Use the repository style: H1, `**Status:**`/`**Date:**`, numbered sections, tables, and
  `text` diagrams. Keep instructions concise and discoverable.

## 12. Risk, change, and dependency management

### 12.1 Risk register

The living register is this table. Review it at every change and before every release.
Accepting a risk requires owner approval and a review date.

| ID | Risk | I/L | Score | Mitigation | Verification | Owner | Status | Review |
|---|---|---|---|---|---|---|---|---|
| R-001 | `fsrs` crate upstream drift or an accidental range change silently alters optimizer output. | 5/2 | 10 | Keep `=6.6.2`; bump only by an approved change; require one resolved version and bit-identity. | `cargo tree -p fsrs-full-core -i fsrs`; optimizer parity suite. | Maintainer | Open | Each release |
| R-002 | py-fsrs reference changes and the hand-written scheduler port silently diverges. | 5/3 | 15 | Treat the scheduler as a port; diff against 6.3.2; regenerate the golden via the reference engine; require zero mismatches. | `uv run pytest tests/parity -v`; independent differential. | Maintainer | Open | Each upstream review |
| R-003 | The gitignored parity fixtures (~278 MB golden, ~139 MB corpus) are lost or become unreproducible. | 4/3 | 12 | Record seeds, generator, and reference-engine provenance; regenerate before release; consider an off-repo hash record. | Regeneration reproduces expected counts; parity suite passes. | Maintainer | Open | Each release |
| R-004 | CI is new and unproven; the first runs may fail or required checks may be skipped. | 4/4 | 16 | Observe the first green run; fix the workflow before claiming CI is established; keep the local gate authoritative meanwhile. | First green CI run; branch protection with required checks. | Owner | Open | 2026-12-07 |
| R-005 | Only a `win_amd64` wheel is evidenced; cross-platform `abi3` behavior is unproven. | 4/3 | 12 | Build and smoke-test Linux/macOS wheels in CI; otherwise publish Windows-only release notes. | CI artifact matrix; clean-environment installs. | Maintainer | Open | Each release |
| R-006 | Toolchain skew: `rust-toolchain.toml` pins 1.97.0 while `rust-version` is 1.77; MSRV is untested. | 3/3 | 9 | Test 1.77 in CI or document 1.97 as the build requirement and align the wording. | `cargo +1.77 check --workspace` or a CI MSRV job. | Maintainer | Open | 2026-12-07 |
| R-007 | Public API surface drift (45 symbols / 21 modules) breaks consumers. | 4/3 | 12 | Keep the API-surface test; additive changes only in minor releases; deprecate before removal. | `uv run pytest tests/architecture/test_api_surface.py`; consumer smoke. | Maintainer | Open | Each release |
| R-008 | Benchmark noise or a debug build is misread as a regression or a pass. | 3/4 | 12 | Release build only; `--repeat 25`; archive JSON; compare on the same machine; respect the ±20% band. | Benchmark build-size line; archived result files. | Maintainer | Open | Each performance change |
| R-009 | Documentation drift: stale status lines, removed section references, missing index. | 3/4 | 12 | Apply the freshness rule; record `GAP-*`; audit docs each release; fix stale current text in a dedicated change. | Stale-phrase grep; link check; change-record docs list. | Maintainer | Open | Each release |
| R-010 | Version or release metadata drift: three version locations; no changelog or tags yet. | 4/3 | 12 | Release checklist compares all three; create the changelog at the first release; tag and publish notes. | Version-consistency check; `git tag`; `dist/` names. | Maintainer | Open | Each release |
| R-011 | Consumer coupling: importing or copying a consumer creates cycles and breaks self-containment. | 5/2 | 10 | Boundary tests and review; consumers depend on the published package; never copy consumer code. | Import-boundary test; import grep. | Maintainer | Open | Each release |
| R-012 | The A10 check hardcodes machine-specific sibling paths and cannot run in CI. | 3/4 | 12 | Document it as local-only; consider environment-driven paths in a future change. | Script inspection; run from the intended workspace. | Maintainer | Open | 2026-12-07 |
| R-013 | The untracked nested `fsrs-full/` clone or duplicate workspace directories are mistaken for this repository. | 2/3 | 6 | Confirm the working directory and remote before editing; never commit the nested clone. | `git status`; `git remote -v`; repository root check. | Maintainer | Open | 2026-12-07 |
| R-014 | Regenerating the large golden corpus in CI adds time and can obscure a real parity failure. | 3/3 | 9 | Regenerate only in the parity job; keep the reference-engine provenance; separate generation from the parity assertion. | CI job timing; clear parity output. | Maintainer | Open | 2026-12-07 |
| R-015 | `optimal_retention` is slow (16–180 simulations per evaluation) and cannot be cancelled. | 3/3 | 9 | Keep it off the interactive path; grid plus `expected_workload` bracketing; `auto` skips it above 200k card-days; explicit `method=optimal` only. | Forecast tests; simulated CLI runs. | Maintainer | Open | Each simulation change |
| R-016 | Invalid probability rows or edge inputs could panic inside the upstream simulator. | 4/3 | 12 | Validate weights, retention, limits, card state and every probability row before calling; map failures to `SimulationError`. | Rust unit tests; `tests/unit/adapters/test_simulation_adapter.py`. | Maintainer | Open | Each simulation change |
| R-017 | Schedule and upstream projections diverge because of f32 vs f64, timezone/DST and exact step delays. | 3/3 | 9 | Every result carries `method` and `assumptions`; `both` returns a divergence block; the two are never averaged. | `test_forecast.py`; `docs/simulation.md`. | Maintainer | Open | Each simulation change |
| R-018 | A finite forecast horizon hides backlog or an unbounded schedule. | 3/3 | 9 | Report `truncated`, `backlog_at_end`, `pending_new_at_end`; a truncated scenario is never feasible. | `test_review_limit_builds_a_backlog_and_truncates`. | Maintainer | Open | Each simulation change |
| R-019 | FSRS Helper formulas are transcribed into parity tests, not imported; an upstream change is not detected automatically. | 3/2 | 6 | Keep the transcribed reference module and grids; review the add-on release notes when the helper changes. | `tests/parity/test_planning_parity.py`; `docs/parity-report.md`. | Maintainer | Open | Each planning change |

### 12.2 Change requests

Evaluate:

1. Why the change is needed.
2. Requirements and components affected.
3. Compatibility and migration implications.
4. Test and documentation changes.
5. Release and parity impact.
6. Whether owner approval or a major-class change is required.

Do not expand scope without updating the change record and its dependencies.

### 12.3 Dependency management

- Update via `uv` and `cargo`; both lockfiles are committed.
- Keep the `fsrs` crate pin exact.
- Treat py-fsrs and `fsrs-rs-python` as dev-only parity references.
- Review dependency and upstream changes for behavior, security, and license implications.
- Pin CI tool versions and the Rust toolchain.
- Do not vendor, fork, or patch an upstream.

## 13. Maintenance and long-term evolution

This is the current lifecycle stage: post-0.2.0 maintenance and controlled enhancement.

Establish ongoing processes for:

- Bug intake, classification, prioritization, and resolution.
- Security and dependency updates.
- Upstream synchronization with `fsrs` and py-fsrs.
- Performance regression monitoring against `benchmarks/results/`.
- Compatibility with supported Python versions and platforms.
- Parity-fixture regeneration and provenance.
- Public API deprecation and migration.
- Technical-debt assessment and architecture review.
- Documentation and test-suite maintenance.
- Release support and incident response.

Change classes from §6 apply. Deprecate a public symbol for at least one minor release
before removal. Reassess abstractions periodically as the package grows.

Architecture review is mandatory when a change is parity-affecting, breaks the public API,
adds a dependency, claims a new platform, loses a fixture, or moves the Rust/Python
boundary.

Keep all FSRS math in Rust. Resist scope creep into application features; those belong to
the consuming application or a separate module.

## 14. Definition of Done and quality gates

A **task** is done when:

- Acceptance criteria are satisfied.
- The implementation is integrated.
- Relevant automated tests pass.
- No known critical regression remains.
- Security and performance implications are addressed.
- Contracts, migrations, and fixtures are compatible or documented.
- Documentation is updated.
- Evidence and remaining limitations are recorded.

A **bounded change** is done when its change record, requirements, tests, documentation,
and verification evidence are complete, the risk register is reviewed, and the owner has
reviewed the result.

A **release** is done when the release checklist passes and the artifact is verified in its
target environment.

Gate levels:

- **Fast local gate** — every change.
- **Parity gate** — every parity-affecting change and every release.
- **Release gate** — the full gate plus artifact audit and clean-environment smoke.

`A1`–`A10` must not regress. An amendment requires owner approval and a change record, as
happened for A7 and A8. Exceptions and waivers require owner approval, a stated scope, an
expiry date, a compensating control, and a risk-register entry. No "done" without observed
command output.

## 15. AI-agent workflow and continuity

At the start of every substantial session:

1. Read `AGENTS.md`, this document, `README.md`, `docs/architecture.md`,
   `docs/optimization.md`, `docs/parity-report.md`, and the latest change/phase record.
2. Inspect `git status`, recent commits, dependency locks, and fixture presence.
3. Identify the active change and its scope.
4. Verify the baseline build and tests.
5. Inspect the existing implementation before editing.
6. Establish a verification plan.

At the end of the session, report:

- Work completed.
- Files and modules changed.
- Requirements and change IDs addressed.
- Commands executed and their outcomes.
- Unverified assumptions and outstanding defects.
- Decisions made or proposed.
- Documentation updated.
- Recommended next task.

Record durable state in repository-managed documents, not only in conversation. For
concurrent agents, assign explicit file/module ownership, minimize overlapping writes, and
integrate independently reviewed changes through version control.

Review cadence: evidence per change, an audit per release, and periodic dependency and
security reviews.

## 16. Immediate execution directive and phase status

| Phase | Status |
|---|---|
| 0 — Baseline and parity harness | **Complete**, 2026-11-04, gate G0 PASS. |
| 1 — Rust workspace and native module | **Complete**, gate G1 PASS. |
| 2 — Scheduler port | **Complete**, gate G2 PASS, 0 mismatches over 347,699 reviews. |
| 3 — Optimizer port and status policy | **Complete**, gate G3 PASS, bit-identical f32 vectors. |
| 4 — Python integration | **Complete**, gate G4 PASS. |
| 5 — CLI | **Complete**, gate G5 PASS, exit codes 0–4. |
| 6 — Independent verification / acceptance | **Complete**, gate G6 PASS, A1–A10 PASS. |
| 7 — Documentation and handover | **Complete**, 2026-11-04. |
| Governance adoption | **Active**, 2026-11-07. |
| CI workflow | **Committed**, 2026-11-07; unproven until the first green run. |
| Release | **Implemented and locally packaged**, not released. |

Current mode: maintenance and controlled enhancement. `CHANGE-01` (simulation,
forecasting and retention experiments) is the active record; there is no
greenfield work.

Known gaps are tracked with `GAP-NN`. At adoption:

| ID | Gap |
|---|---|
| GAP-001 | No published release, no git tag, and no proven publication channel. |
| GAP-002 | No `CHANGELOG.md` or release notes yet. |
| GAP-003 | Only a `win_amd64` wheel is evidenced; Linux/macOS support is unproven. |
| GAP-004 | `rust-toolchain.toml` pins 1.97.0 while `rust-version` is 1.77; MSRV is untested. |
| GAP-005 | **Resolved 2026-11-07:** the stale optimizer-deferred sentence and legacy package names in `docs/db-contract.md` were corrected. |
| GAP-006 | Some phase reports cite `AGENTS.md` sections that no longer exist. |
| GAP-007 | Large parity fixtures are gitignored; only `ulp_probe.csv` is committed. |
| GAP-008 | No `docs/README.md` documentation index. |
| GAP-009 | No `docs/decisions/` ADR tree. |
| GAP-010 | No living roadmap or change-record directory; phase history ends at phase 7. |
| GAP-011 | No requirement-ID backfill for existing behavior; only A1–A10 and G0–G6 exist. |
| GAP-012 | No risk register existed before this document; R-001–R-014 are seeded here. |
| GAP-013 | No product brief or initialization report. |
| GAP-014 | `scripts/check_a10.py` hardcodes machine-specific absolute paths. |
| GAP-015 | Version consistency is enforced by the CI lint job; no local test enforces it. |
| GAP-016 | An untracked nested `fsrs-full/` clone exists in the working tree and must never be committed. |
| GAP-017 | Test-count drift: `AGENTS.md` says 455 tests; collection counts can differ; counts are snapshots. |
| GAP-018 | Scheduler speed is reported as 3.13× in `README.md` and 3.33× in the parity report because of different runs; do not flatten to one unqualified number. |
| GAP-019 | No automated dependency vulnerability or license scanning. |
| GAP-020 | Packaging smoke is defined only in the new, unproven CI workflow; there is no local automated smoke test. |

Directive: do not re-scaffold or rewrite the package. Start each enhancement as a bounded
change with a parity-impact statement. Proceed on low-risk reversible assumptions; request
an owner decision for consequential ambiguity.

## Appendix A — Verification commands

```console
# 0. Environment and native build
uv sync --all-groups
uv run maturin develop --release        # REQUIRED before benchmarking

# 1. Fast local gate — every change
uv run pytest
uv run mypy
uv run ruff check
cargo test --workspace
cargo clippy --workspace --all-targets -- -D warnings
cargo fmt --all -- --check

# 2. Architecture and parity gate — every API/parity-affecting change
uv run pytest tests/architecture -v
uv run pytest tests/parity -v

# 3. Upstream pin check — every optimizer/upstream change
cargo tree -p fsrs-full-core -i fsrs    # must show exactly one version

# 4. Boundary check — local only
uv run python scripts/check_a10.py

# 5. Performance evidence — release build only, not every change
uv run python benchmarks/bench_scheduler.py
uv run python benchmarks/bench_optimizer.py --repeat 25

# 6. Fixture regeneration — only when reference behavior changes
uv run pytest tests/parity/test_scheduler_parity.py --write-golden
uv run python -m tests.parity.gen_ulp_fixture

# 7. Release artifacts
uv build                                # wheel + sdist into dist/
```

Notes:

- Run `maturin develop --release` before any benchmark. The debug extension measures
  ~1.79× and is not evidence.
- `uv run pytest tests/parity -v` is the parity contract; never weaken it.
- Golden regeneration must run through `ReferencePyFsrsEngine`, never the Rust engine.
- `scripts/check_a10.py` contains machine-specific paths. It is a local integrity check,
  not a portable CI command.
- CI differs from the local full-suite command: the `test` job excludes `tests/parity`
  because the large fixtures are gitignored, and the `parity` job regenerates them first.

## Appendix B — Bounded-change template

```text
CHANGE-NN — <name>
- Status / date:
- Class: P | E | M | X (X may combine)
- Objective:
- Requirement IDs:
- Rationale:
- Dependencies:
- Affected modules/interfaces:
- In scope:
- Out of scope:
- Acceptance criteria:
- Tests (Rust unit / architecture / contract / integration / parity / performance):
- Verification commands:
- Documentation updates:
- Evidence:
- Risks and limitations:
- Owner approval:
- Commit links:
```

Status vocabulary: proposed, approved, in progress, verified, closed, superseded.
Accepted records are historical; supersede rather than rewrite.

## Appendix C — Requirement ID scheme

```text
REQ-API-NNN      public Python API, imports, signatures, errors
REQ-SCHED-NNN    scheduler formulas, state machine, intervals, fuzzing
REQ-OPT-NNN      optimizer items, thresholds, 21 parameters, non-persistence
REQ-NATIVE-NNN   fsrs_core._native ABI, 14 functions + NativeScheduler, units, error mapping
REQ-SIM-NNN      forecasting, retention experiments, synthetic histories, deck export
REQ-PLAN-NNN     planning math primitives: interval, retrievability, fuzz bounds
REQ-CLI-NNN      fsrs-full / fsrs-full-cli, JSONL/CSV, exit codes
REQ-DB-NNN       ports, UnitOfWork, run_store_contract, contract version
REQ-PAR-NNN      bit-exact scheduler and optimizer parity
NFR-PERF-NNN     A7/A8 thresholds, release-build measurement, noise
NFR-COMPAT-NNN   Python >= 3.11, abi3-py311, platform tags, Rust versions
NFR-REL-NNN      wheel/sdist, version sync, artifact audit, publication
NFR-SEC-NNN      supply chain, untrusted input, no secrets/network/telemetry
NFR-MAINT-NNN    docs freshness, test runtime, no torch, maintainability
CHANGE-NN        bounded change record
R-NN             risk
GAP-NN           confirmed gap or missing requirement
```

`A1`–`A10` and `G0`–`G6` are historical. New requirements add IDs and acceptance criteria
at creation; backfill only when an area is touched.

## Appendix D — Risk register format

Fields: ID, risk, impact (1–5), likelihood (1–5), score (impact × likelihood), mitigation,
verification, owner, status (open / mitigated / accepted / closed), review date.

The seeded register is §12.1. Accepting a risk requires owner approval and a review date.
The register is reviewed at every change and before every release.

## Appendix E — Adaptation notes for the source brief

The source brief was written for a different product. It is retained only as a process
template; it is not authority here.

| Source concept | This repository |
|---|---|
| React/Tauri workbench, Dockview, panel registry, design tokens | No UI. The interface is the Python API, native ABI, CLI, and persistence contract. |
| FastAPI, HTTP `/v1`, OpenAPI snapshot | No HTTP server and no API snapshot; the public Python surface is the contract. |
| SQLite/PostgreSQL, migrations, backups | No database. `docs/db-contract.md` describes ports a separate DB module implements. |
| Docker, staging, production deployment | Not applicable. The artifact is a wheel and sdist; consumers deploy. |
| Multi-user auth, tokens, Argon2id, CSP | Not applicable. The library has no accounts, network, or stored user data. |
| Product brief, initialization report | Absent. `README.md` frames the product; phase reports are historical evidence. |
| ADR tree (`docs/decisions/`) | Absent. Decisions live in technical docs, phase reports, and change records. |
| `docs/tasks/slice-roadmap.md`, vertical slices | Replaced by `CHANGE-NN` records and a maintenance stream. |
| `CLAUDE.md` as the agent entry point | `AGENTS.md` is the entry point. There is no `CLAUDE.md`. |
| `.github/workflows/ci.yml` in the source product | This repository now has its own `.github/workflows/ci.yml` with the gates in §9.2. |
| Read-only `fsrs-full` sibling dependency | Inverted: this repository **is** `fsrs-full`; `fsrs-core` is the read-only reference. |
| AI study assistant features | Out of scope. This repository contains no AI features. |

Non-applicable sections were replaced rather than deleted so the governance skeleton stays
complete and auditable. If the repository is moved, it carries its own process, commands,
and evidence; no sibling governance document is required.
