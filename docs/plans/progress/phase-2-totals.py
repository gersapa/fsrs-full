"""Phase 2 evidence helper: totals for one pass over the golden corpus.

    uv run python docs/plans/progress/phase-2-totals.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))

from tests.parity.test_scheduler_parity import run_corpus  # noqa: E402


def main() -> int:
    started = time.perf_counter()
    result = run_corpus()
    elapsed = time.perf_counter() - started
    print(f"singles={result.singles} chains={result.chains} reviews={result.reviews}")
    print(f"mismatched_fields={len(result.failures)}")
    print(f"elapsed={elapsed:.2f}s")
    print(result.summary())
    return 0 if not result.failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
