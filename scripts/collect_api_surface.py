"""Collect the exact `fsrs_core` API surface consumed by `fsrs_cards`.

Read-only over the consumer app. Emits a JSON manifest that
`tests/architecture/test_api_surface.py` asserts against (acceptance criterion A5).

Usage:
    uv run python scripts/collect_api_surface.py
"""

from __future__ import annotations

import ast
import json
import pathlib
import sys

CONSUMER_SRC = pathlib.Path(r"D:\_Projects\fsrs_cards\apps\api\src")
OUT = pathlib.Path(__file__).resolve().parents[1] / "docs" / "plans" / "api-surface.json"


def collect() -> dict[str, list[str]]:
    surface: dict[str, set[str]] = {}
    modules_used: set[str] = set()

    for path in sorted(CONSUMER_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "fsrs_core" or node.module.startswith("fsrs_core."):
                    symbols = surface.setdefault(node.module, set())
                    for alias in node.names:
                        if alias.name != "*":
                            symbols.add(alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "fsrs_core" or alias.name.startswith("fsrs_core."):
                        surface.setdefault(alias.name, set())
                        modules_used.add(alias.name)
            elif isinstance(node, ast.Attribute):
                # `fsrs_core.X` attribute access after plain `import fsrs_core`
                if isinstance(node.value, ast.Name) and node.value.id == "fsrs_core":
                    surface.setdefault("fsrs_core", set()).add(node.attr)

    return {mod: sorted(syms) for mod, syms in sorted(surface.items())}


def main() -> int:
    if not CONSUMER_SRC.is_dir():
        print(f"consumer source not found: {CONSUMER_SRC}", file=sys.stderr)
        return 1
    surface = collect()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(surface, indent=2) + "\n", encoding="utf-8")
    total = sum(len(v) for v in surface.values())
    print(f"{len(surface)} modules, {total} symbols -> {OUT}")
    for mod, syms in surface.items():
        print(f"  {mod}: {', '.join(syms) if syms else '(module only)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
