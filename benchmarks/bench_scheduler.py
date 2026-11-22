"""Scheduler throughput benchmark (criterion A7).

Compares the two engines a consumer can actually call, over the same reviews:

* ``reference`` -- :class:`fsrs_core.adapters.fsrs.reference_engine.ReferencePyFsrsEngine`,
  the old adapter over ``py-fsrs 6.3.2``. **It constructs a fresh
  ``fsrs.Scheduler`` per call**, because that is exactly what the old adapter did
  and therefore what the application actually paid. That is the baseline A7 is
  measured against.
* ``rust`` -- :class:`fsrs_core.adapters.fsrs.engine.RustFsrsEngine`, which calls
  ``fsrs_core._native`` once per review.

Both loops do identical work with identical inputs, and the runs are
**interleaved**: for each repetition the reference runs, then Rust. A load spike
therefore hits both sides of the same repetition instead of biasing one
implementation's block. Warm up once per implementation, then report the median
of ``--repeat`` (default 5) repetitions, in wall-clock seconds and in
``time.process_time`` seconds (the second removes scheduler noise and is reported
as a cross-check, not as the criterion).

.. warning::
   ``maturin develop`` builds a **debug** extension by default. Measure the
   artifact that ships: run ``uv run maturin develop --release`` first. On a debug
   build the same benchmark reports ~1.8x instead of ~3x, because the native math
   is unoptimized. This script detects the common size signature of a debug
   extension and says so.

Usage (from the repository root):

    uv run maturin develop --release
    uv run python benchmarks/bench_scheduler.py
    uv run python benchmarks/bench_scheduler.py --calls 200000 --repeat 3
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

REPO_ROOT = Path(__file__).resolve().parents[1]
for entry in (REPO_ROOT / "src", REPO_ROOT):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from fsrs_core import _native  # noqa: E402
from fsrs_core.adapters.fsrs.engine import RustFsrsEngine  # noqa: E402
from fsrs_core.adapters.fsrs.reference_engine import ReferencePyFsrsEngine  # noqa: E402
from fsrs_core.domain.card import Card  # noqa: E402
from fsrs_core.domain.config import SchedulerConfig  # noqa: E402
from fsrs_core.kernel.enums import Rating, State  # noqa: E402
from fsrs_core.kernel.ids import CardId, PresetId, UserId  # noqa: E402

AT = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
DEFAULT_CALLS = 1_000_000
DEFAULT_REPEAT = 5
RESULTS_PATH = Path(__file__).resolve().parent / "results" / "scheduler_bench.json"

USER = UserId(UUID(int=1))
PRESET = PresetId(UUID(int=2))
CARD_ID = CardId(UUID(int=3))

CONFIG = SchedulerConfig(
    learning_steps=(timedelta(minutes=1), timedelta(minutes=10)),
    relearning_steps=(timedelta(minutes=10),),
    maximum_interval=36500,
    enable_fuzzing=False,
)
CARD = Card(
    id=CARD_ID,
    user_id=USER,
    preset_id=PRESET,
    state=State.REVIEW,
    step=None,
    stability=10.0,
    difficulty=5.0,
    due=AT,
    last_review=AT - timedelta(days=10),
    created_at=AT,
    updated_at=AT,
    reps=10,
    lapses=0,
)

#: The rating cycles so the loop is not one perfectly predictable branch.
RATINGS = (Rating.AGAIN, Rating.HARD, Rating.GOOD, Rating.EASY)


# --------------------------------------------------------------------------- #
# Machine information
# --------------------------------------------------------------------------- #


def cpu_name() -> str:
    if sys.platform == "win32":
        try:
            completed = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Processor).Name",
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if completed.returncode == 0 and completed.stdout.strip():
                return completed.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return platform.processor() or platform.machine()


def rustc_version() -> str:
    try:
        completed = subprocess.run(
            ["rustc", "--version"], capture_output=True, text=True, timeout=20
        )
        if completed.returncode == 0:
            return completed.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def machine_info() -> dict[str, object]:
    return {
        "cpu": cpu_name(),
        "logical_cpus": os.cpu_count(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "rustc": rustc_version(),
        "native_version": getattr(_native, "__version__", "unknown"),
    }


def build_profile_note() -> tuple[str, str]:
    """Report the size of the installed extension and guess its build profile.

    ``maturin develop`` defaults to the dev profile, which is ~2x larger and
    several times slower than a release build. Size is a heuristic, not proof,
    so the note is written as a warning rather than a gate.
    """
    path = Path(_native.__file__)
    try:
        size = path.stat().st_size
    except OSError:  # pragma: no cover - defensive
        return ("unknown", f"{path}: size unavailable")
    if size > 1_200_000:
        return (
            "likely-debug",
            f"{path.name} is {size} bytes; this looks like a debug extension. "
            "`uv run maturin develop` builds debug by default; run "
            "`uv run maturin develop --release` before measuring performance.",
        )
    return ("likely-release", f"{path.name} is {size} bytes")


# --------------------------------------------------------------------------- #
# Loops
# --------------------------------------------------------------------------- #


def reference_loop(calls: int) -> None:
    engine = ReferencePyFsrsEngine()
    for index in range(calls):
        engine.review(
            CARD,
            RATINGS[index & 3],
            AT,
            10,
            10,
            CONFIG,
            fuzzing=False,
        )


def rust_loop(calls: int) -> None:
    engine = RustFsrsEngine()
    for index in range(calls):
        engine.review(
            CARD,
            RATINGS[index & 3],
            AT,
            10,
            10,
            CONFIG,
            fuzzing=False,
        )


def reused_scheduler_loop(calls: int) -> None:
    """Informational: py-fsrs with the ``Scheduler`` built once."""
    import fsrs

    from fsrs_core.adapters.fsrs.mapping import to_fsrs_card, to_fsrs_rating

    scheduler = fsrs.Scheduler(
        parameters=CONFIG.parameters,
        desired_retention=CONFIG.desired_retention,
        learning_steps=CONFIG.learning_steps,
        relearning_steps=CONFIG.relearning_steps,
        maximum_interval=CONFIG.maximum_interval,
        enable_fuzzing=False,
    )
    fsrs_card = to_fsrs_card(CARD)
    for index in range(calls):
        scheduler.review_card(
            fsrs_card,
            to_fsrs_rating(RATINGS[index & 3]),
            review_datetime=AT,
        )


def native_loop(calls: int) -> None:
    """Informational: the native call with primitives, no adapter."""
    weights = CONFIG.parameters
    for index in range(calls):
        _native.review(
            2,
            None,
            10.0,
            5.0,
            int(RATINGS[index & 3]),
            10,
            weights,
            0.9,
            [60_000_000, 600_000_000],
            [600_000_000],
            36500,
            False,
            None,
        )


# --------------------------------------------------------------------------- #
# Driver
# --------------------------------------------------------------------------- #


def measure_interleaved(
    loops: list[tuple[str, Callable[[int], None]]], calls: int, repeat: int
) -> list[dict[str, object]]:
    """Warm up once per implementation, then alternate them for ``repeat`` rounds."""
    warmup = min(calls, max(1, calls // 50))
    for _, function in loops:
        function(warmup)

    wall: dict[str, list[float]] = {label: [] for label, _ in loops}
    cpu: dict[str, list[float]] = {label: [] for label, _ in loops}

    for _ in range(repeat):
        for label, function in loops:
            wall_started = time.perf_counter()
            cpu_started = time.process_time()
            function(calls)
            wall[label].append(time.perf_counter() - wall_started)
            cpu[label].append(time.process_time() - cpu_started)

    rows: list[dict[str, object]] = []
    for label, _ in loops:
        runs = wall[label]
        rows.append(
            {
                "label": label,
                "calls": calls,
                "repeat": repeat,
                "runs_seconds": [round(value, 4) for value in runs],
                "median_seconds": round(statistics.median(runs), 4),
                "min_seconds": round(min(runs), 4),
                "median_cpu_seconds": round(statistics.median(cpu[label]), 4),
                "calls_per_second": round(calls / statistics.median(runs)),
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=DEFAULT_CALLS)
    parser.add_argument("--repeat", type=int, default=DEFAULT_REPEAT)
    parser.add_argument(
        "--with-informational",
        action="store_true",
        help="Also time py-fsrs with a reused Scheduler and the raw native call (slow).",
    )
    args = parser.parse_args(argv)

    info = machine_info()
    profile, profile_note = build_profile_note()
    print(json.dumps({"machine": info, "build_profile": profile, "note": profile_note}, indent=2))
    if profile == "likely-debug":
        print(f"*** WARNING: {profile_note}\n")

    loops: list[tuple[str, Callable[[int], None]]] = [
        ("reference (PyFsrsEngine, Scheduler per call)", reference_loop),
        ("rust (RustFsrsEngine)", rust_loop),
    ]
    if args.with_informational:
        loops.append(("info: py-fsrs, one reused Scheduler", reused_scheduler_loop))
        loops.append(("info: native review() only", native_loop))

    results = measure_interleaved(loops, args.calls, args.repeat)

    reference = results[0]["median_seconds"]
    rust = results[1]["median_seconds"]
    assert isinstance(reference, float) and isinstance(rust, float)
    ratio = reference / rust
    reference_cpu = results[0]["median_cpu_seconds"]
    rust_cpu = results[1]["median_cpu_seconds"]
    assert isinstance(reference_cpu, float) and isinstance(rust_cpu, float)
    cpu_ratio = reference_cpu / rust_cpu

    table = [
        "",
        f"{'implementation':<52}{'median s':>10}{'min s':>10}{'reviews/s':>12}{'ratio':>8}",
        "-" * 92,
    ]
    for row in results:
        median = row["median_seconds"]
        assert isinstance(median, float)
        table.append(
            f"{row['label']:<52}{median:>10.3f}{row['min_seconds']:>10.3f}"
            f"{row['calls_per_second']:>12,}{reference / median:>7.2f}x"
        )
    table.append("")
    table.append(
        f"calls per run: {args.calls:,}   repeat: {args.repeat}   interleaved, median"
    )
    table.append(f"build profile: {profile} ({profile_note})")
    table.append(f"cpu-time cross-check: {cpu_ratio:.2f}x (wall clock is the criterion)")
    table.append(
        f"A7 (scheduler >= 2x the old adapter): ratio {ratio:.2f}x -> "
        f"{'PASS' if ratio >= 2.0 else 'FAIL'}"
    )
    print("\n".join(table))

    payload = {
        "criterion": "A7",
        "baseline": "ReferencePyFsrsEngine (a fresh py-fsrs Scheduler per review call)",
        "machine": info,
        "build_profile": profile,
        "build_profile_note": profile_note,
        "calls": args.calls,
        "repeat": args.repeat,
        "interleaved": True,
        "results": results,
        "rust_vs_reference_ratio": round(ratio, 3),
        "cpu_time_ratio": round(cpu_ratio, 3),
        "passes": ratio >= 2.0,
    }
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")
    print(f"\nwritten to {RESULTS_PATH}")
    return 0 if ratio >= 2.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
