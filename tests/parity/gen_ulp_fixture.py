"""Generate the ULP-probe fixture for ``E.powf`` vs Python's ``math.e ** x``.

``py-fsrs 6.3.2`` writes ``math.e ** y`` in three places
(``_short_term_stability``, ``_next_forget_stability``,
``_next_recall_stability``).  Python's ``**`` on floats lowers to the C
``pow(2.718281828459045, y)``; the Rust port uses
``std::f64::consts::E.powf(y)``.  Both are supposed to reach the same libm, but
that is an assumption, not a fact, so this script freezes the reference side and
``crates/fsrs-full-core/src/bin/ulp_probe.rs`` checks it bit for bit.

The fixture stores raw IEEE-754 bit patterns, not decimal text: the whole point
is that ``float(repr(x))`` never has to be trusted.

Regenerate with::

    uv run python -m tests.parity.gen_ulp_fixture
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
ULP_FIXTURE_PATH = FIXTURES_DIR / "ulp_probe.csv"

#: x runs over ``[-50, 50]`` in steps of ``1e-3``: 100,001 points.
X_MIN = -50.0
X_MAX = 50.0
X_STEP = 1e-3


def _hex(value: float) -> str:
    """The 8 bytes of ``value`` as lowercase hex, little-endian."""
    return struct.pack("<d", value).hex()


def probe_points() -> list[float]:
    """The fixed ``x`` grid. Integer arithmetic in the loop index only."""
    count = round((X_MAX - X_MIN) / X_STEP) + 1
    return [X_MIN + index * X_STEP for index in range(count)]


def write_fixture(path: Path = ULP_FIXTURE_PATH) -> int:
    """Write ``x_hex,e_hex`` lines; return the number of points written."""
    points = probe_points()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for x in points:
            handle.write(f"{_hex(x)},{_hex(math.e**x)}\n")
    return len(points)


def main() -> int:
    count = write_fixture()
    print(f"{ULP_FIXTURE_PATH.name}: {count} points")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
