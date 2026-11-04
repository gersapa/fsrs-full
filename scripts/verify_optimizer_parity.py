"""Independent G3 verification: bit-identity, determinism, thread sensitivity.

Compares `fsrs_core._native.compute_parameters` against `fsrs_rs_python 0.9.3`
element-wise by f32 bit pattern on every Phase 3 corpus, and prints a combined
digest so runs under different `RAYON_NUM_THREADS` can be compared for equality.

Usage (from the repository root):

    $env:PYTHONPATH = "."
    uv run python scripts/verify_optimizer_parity.py
"""

from __future__ import annotations

import hashlib
import os
import struct
import sys

from fsrs_core import _native
from tests.parity.test_optimizer_parity import (
    CORPORA,
    _reference_optimize,
    make_corpus,
    to_sequences,
)


def _f32_key(values: list[float]) -> str:
    return hashlib.sha256(b"".join(struct.pack("<f", v) for v in values)).hexdigest()


def main() -> int:
    threads = os.environ.get("RAYON_NUM_THREADS", "(unset)")
    worst = 0.0
    digests: list[str] = []
    for label, log_count, card_count, seed in CORPORA:
        logs = make_corpus(log_count, card_count, seed)
        rust = _native.compute_parameters(to_sequences(logs))
        reference = _reference_optimize(logs)
        if len(rust) != len(reference) != 21:
            print(f"{label}: length mismatch {len(rust)}/{len(reference)}")
            return 1
        identical = all(
            struct.pack("<f", a) == struct.pack("<f", b)
            for a, b in zip(rust, reference, strict=True)
        )
        diff = max(abs(a - b) for a, b in zip(rust, reference, strict=True))
        worst = max(worst, diff)
        digests.append(_f32_key(rust))
        print(
            f"{label:>9}  logs={log_count:>6}  cards={card_count:>3}  "
            f"bit_identical={identical}  max_abs_diff={diff!r}  sha={digests[-1][:16]}"
        )
    combined = hashlib.sha256("".join(digests).encode()).hexdigest()
    print(f"threads={threads}  worst_diff={worst!r}")
    print(f"COMBINED={combined}")
    return 0 if worst == 0.0 else 1


if __name__ == "__main__":
    sys.exit(main())
