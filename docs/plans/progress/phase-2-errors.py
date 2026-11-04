"""Phase 2 evidence helper: the `validate_config` error message, side by side.

`trap T12` requires the native `ValueError` to be byte-identical to `py-fsrs`'.

    uv run python docs/plans/progress/phase-2-errors.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_ROOT / "src"))

import fsrs  # noqa: E402  (dev-only reference)

from fsrs_core import _native  # noqa: E402
from fsrs_core.kernel.defaults import DEFAULT_FSRS6_PARAMETERS  # noqa: E402

STEPS = [60_000_000, 600_000_000]
RELEARNING = [600_000_000]


def native_message(weights: list[float]) -> str:
    try:
        _native.validate_config(weights, 0.9, STEPS, RELEARNING, 36_500)
    except ValueError as error:
        return str(error)
    return "<no error>"


def reference_message(weights: list[float]) -> str:
    try:
        fsrs.Scheduler(parameters=weights, desired_retention=0.9)
    except ValueError as error:
        return str(error)
    return "<no error>"


def report(label: str, weights: list[float]) -> bool:
    native = native_message(weights)
    reference = reference_message(weights)
    same = native == reference
    print(f"{label}: {'IDENTICAL' if same else 'DIFFERENT'}")
    print("--- native ---")
    print(native)
    if not same:
        print("--- reference ---")
        print(reference)
    return same


def main() -> int:
    defaults = list(DEFAULT_FSRS6_PARAMETERS)
    ok = True

    # Several offenders at once: order, index, and float formatting.
    broken = list(defaults)
    broken[3] = -1.0
    broken[5] = 99.5
    broken[20] = 0.25
    ok &= report("three offending weights", broken)

    # A single offender with awkward formatting.
    ok &= report("one offending weight", [-1.0, *defaults[1:]])

    # Boundary values are accepted by both.
    ok &= report("all at the lower bound", [0.001, 0.001, 0.001, 0.001, 1.0, 0.001, 0.001,
                                            0.001, 0.0, 0.0, 0.001, 0.001, 0.001, 0.001,
                                            0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.1])
    ok &= report("all at the upper bound", [100.0, 100.0, 100.0, 100.0, 10.0, 4.0, 4.0,
                                            0.75, 4.5, 0.8, 3.5, 5.0, 0.25, 0.9,
                                            4.0, 1.0, 6.0, 2.0, 2.0, 0.8, 0.8])

    # Wrong length.
    print("wrong length:", repr(native_message([0.212, 1.2931, 2.3065])))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
