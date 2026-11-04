"""Phase 2 smoke check: the first N golden records through the native engine.

Kept as evidence for `docs/plans/progress/phase-2.md`. The full gate is
`uv run pytest tests/parity/test_scheduler_parity.py`; this only shortens the
feedback loop while iterating.

    uv run python docs/plans/progress/phase-2-smoke.py [limit]
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))

from tests.parity.test_scheduler_parity import (  # noqa: E402
    GOLDEN_PATH,
    _compare_retrievability,
    _compare_review,
    _config_dimensions,
)


def main(limit: int = 2000) -> int:
    fields: Counter[str] = Counter()
    shown = 0
    reviewed = 0
    records = 0
    with GOLDEN_PATH.open(encoding="utf-8") as handle:
        for records, line in enumerate(handle, start=1):
            if records > limit:
                records -= 1
                break
            record = json.loads(line)
            case = record["case"]
            expected = record["expected"]
            at = datetime.fromisoformat(case["start_utc"])
            for position, step in enumerate(case["steps"]):
                reviewed += 1
                dimensions = _config_dimensions(case, step)
                failures = _compare_retrievability(
                    case_id=case["case_id"],
                    kind=case["kind"],
                    step_index=position,
                    step=step,
                    config=case["config"],
                    expected=expected["retrievability"][position],
                    dimensions=dimensions,
                ) + _compare_review(
                    case_id=case["case_id"],
                    kind=case["kind"],
                    step_index=position,
                    step=step,
                    config=case["config"],
                    at=at,
                    expected=expected["outcomes"][position],
                    dimensions=dimensions,
                )
                for failure in failures:
                    fields[failure.field] += 1
                    if shown < 10:
                        shown += 1
                        print(
                            f"{failure.case_id} step {failure.step_index} {failure.field}: "
                            f"expected {failure.expected!r} got {failure.actual!r} "
                            f"{dimensions}"
                        )
                at += timedelta(days=step[5])
    print(f"records={records} reviews={reviewed} mismatches={sum(fields.values())}")
    print(f"by field: {dict(fields)}")
    return 0 if not fields else 1


if __name__ == "__main__":
    raise SystemExit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 2000))
