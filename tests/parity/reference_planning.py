"""Independent reference formulas for FSRS Helper parity tests.

Transcribed from the FSRS Helper add-on, with attribution:

    FSRS Helper (add-on 759844606)
    https://github.com/open-spaced-repetition/fsrs4anki-helper
    Copyright (c) 2022 Open Spaced Repetition
    MIT License

These are intentionally plain Python transcriptions, not imports. The add-on is
not a dependency; keeping the formulas here means a change in the add-on is not
silently adopted.

MIT License

Copyright (c) 2022 Open Spaced Repetition

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

import math

DECAY = -0.2

FUZZ_RANGES = (
    {"start": 2.5, "end": 7.0, "factor": 0.15},
    {"start": 7.0, "end": 20.0, "factor": 0.10},
    {"start": 20.0, "end": math.inf, "factor": 0.05},
)


def power_forgetting_curve(t: float, s: float, decay: float = DECAY) -> float:
    factor = 0.9 ** (1 / decay) - 1
    return (1 + factor * t / s) ** decay


def next_interval(s: float, r: float, decay: float = DECAY) -> int:
    factor = 0.9 ** (1 / decay) - 1
    ivl = s / factor * (r ** (1 / decay) - 1)
    return max(1, int(round(ivl)))


def next_interval_capped(
    s: float,
    r: float,
    decay: float,
    maximum_interval: int,
) -> int:
    return min(next_interval(s, r, decay), maximum_interval)


def get_fuzz_range(
    interval: int,
    last_interval: int,
    maximum_interval: int,
) -> tuple[int, int]:
    delta = 1.0
    for fuzz_range in FUZZ_RANGES:
        delta += fuzz_range["factor"] * max(
            min(interval, fuzz_range["end"]) - fuzz_range["start"], 0.0
        )
    interval = min(interval, maximum_interval)
    min_ivl = int(round(interval - delta))
    max_ivl = int(round(interval + delta))
    min_ivl = max(2, min_ivl)
    max_ivl = min(max_ivl, maximum_interval)
    if interval > last_interval:
        min_ivl = max(min_ivl, last_interval + 1)
    min_ivl = min(min_ivl, max_ivl)
    return min_ivl, max_ivl
