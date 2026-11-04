"""Phase 1 smoke test: the native module exposes the final signatures."""

from __future__ import annotations

import fsrs_core._native as native

print("symbols:", sorted(x for x in dir(native) if not x.startswith("__")))
print("version:", native.__version__)
print("doc:", (native.__doc__ or "").splitlines()[0])
print("file:", native.__file__)

calls = {
    "fuzz_range": lambda: native.fuzz_range(10.0, 365),
    "review": lambda: native.review(
        2,
        None,
        10.0,
        5.0,
        3,
        1,
        [0.4] * 21,
        0.9,
        [60_000_000],
        [600_000_000],
        36_500,
        False,
        None,
    ),
    "retrievability": lambda: native.retrievability([0.4] * 21, 0.9, 10.0, 3),
    "validate_config": lambda: native.validate_config(
        [0.4] * 21, 0.9, [60_000_000], [600_000_000], 36_500
    ),
    "build_items": lambda: native.build_items([[(3, 0), (3, 5)]]),
    "compute_parameters": lambda: native.compute_parameters([[(3, 0), (3, 5)]]),
    "optimization_status": lambda: native.optimization_status(500, 10, None, None),
}

for name, call in calls.items():
    try:
        result = call()
    except NotImplementedError as exc:
        print(f"{name}: NotImplementedError -> {exc}")
    else:
        print(f"{name}: returned {result!r}")
