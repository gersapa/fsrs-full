"""The public API surface the consumer app depends on (criterion A5).

``docs/plans/api-surface.json`` is collected from ``D:\\_Projects\\fsrs_cards`` by
``scripts/collect_api_surface.py``: every ``from fsrs_core... import ...`` the app
writes, grouped by module. The point of ``fsrs-full`` being a drop-in replacement
is that no entry may disappear, so this test reads the JSON instead of keeping a
second copy of the list that could drift from it.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

import pytest

SURFACE_PATH = Path(__file__).resolve().parents[2] / "docs" / "plans" / "api-surface.json"

#: Sorted so a failure always lists modules in the same order.
SURFACE: dict[str, list[str]] = json.loads(SURFACE_PATH.read_text(encoding="utf-8"))


def test_the_surface_file_is_not_empty() -> None:
    assert SURFACE, f"{SURFACE_PATH} lists no modules"
    assert all(symbols for symbols in SURFACE.values()), "a module lists no symbols"


@pytest.mark.parametrize(("module_name", "symbols"), sorted(SURFACE.items()))
def test_module_exposes_declared_symbols(module_name: str, symbols: list[str]) -> None:
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:  # pragma: no cover - only on a real regression
        pytest.fail(f"{module_name} is required by the consumer app but cannot be imported: {exc}")

    for symbol in symbols:
        assert hasattr(module, symbol), (
            f"{module_name} is missing {symbol!r}, which the consumer app imports"
        )


def test_the_engine_name_still_exists_where_the_app_imports_it() -> None:
    """A5 is not only about names: the app constructs this class at runtime."""
    module: Any = importlib.import_module("fsrs_core.adapters.fsrs.engine")
    assert callable(module.PyFsrsEngine)
