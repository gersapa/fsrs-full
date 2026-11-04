"""Layering rules and the py-fsrs firewall (criterion A6).

``fsrs-full`` ships one native module and, in production, no ``py-fsrs`` at all.
Two rules make that true rather than aspirational:

1. **Static**: only ``adapters/fsrs`` may import ``fsrs`` (py-fsrs) or
   ``fsrs_core._native``. Everything else talks to a port.
2. **Runtime**: importing the package (or the fsrs adapter package) must not put
   ``fsrs`` in ``sys.modules``. The check runs in a fresh interpreter, because this
   test session has already imported py-fsrs for the parity suites.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src" / "fsrs_core"

#: Third-party packages these layers must never depend on.
FORBIDDEN_THIRD_PARTY = ("sqlalchemy", "fastapi", "torch")


def imported_modules(path: Path) -> Iterator[str]:
    """Every module a file imports, including ``from x import y`` as ``x.y``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if not module:
                continue
            yield module
            for alias in node.names:
                yield f"{module}.{alias.name}"


def imports_py_fsrs(module: str) -> bool:
    return module == "fsrs" or module.startswith("fsrs.")


def imports_native(module: str) -> bool:
    return module == "fsrs_core._native" or module.startswith("fsrs_core._native.")


def _python_files(subpackage: str) -> Iterator[Path]:
    yield from (ROOT / subpackage).rglob("*.py")


def test_py_fsrs_and_the_native_module_are_imported_only_by_the_adapter() -> None:
    for path in ROOT.rglob("*.py"):
        is_adapter = "adapters/fsrs" in path.as_posix()
        for module in imported_modules(path):
            assert is_adapter or not (
                imports_py_fsrs(module) or imports_native(module)
            ), f"{path} imports {module}; only adapters/fsrs may import py-fsrs or the native module"


def test_kernel_and_domain_do_not_depend_outward() -> None:
    forbidden_prefixes = (
        "fsrs_core.adapters",
        "fsrs_core.application",
        "fsrs_core.ports",
        *FORBIDDEN_THIRD_PARTY,
    )
    for subpackage in ("kernel", "domain"):
        for path in _python_files(subpackage):
            for module in imported_modules(path):
                assert not module.startswith(forbidden_prefixes), (
                    f"{path} imports {module}; {subpackage} must stay inward-only"
                )
                assert not (imports_py_fsrs(module) or imports_native(module)), (
                    f"{path} imports {module}; {subpackage} must not reach an engine"
                )


def test_ports_do_not_depend_on_adapters_or_application() -> None:
    forbidden_prefixes = (
        "fsrs_core.adapters",
        "fsrs_core.application",
        *FORBIDDEN_THIRD_PARTY,
    )
    for path in _python_files("ports"):
        for module in imported_modules(path):
            assert not module.startswith(forbidden_prefixes), (
                f"{path} imports {module}; ports must not depend on implementations"
            )
            assert not (imports_py_fsrs(module) or imports_native(module)), (
                f"{path} imports {module}; ports must not reach an engine"
            )


def test_application_does_not_import_adapters_or_engines() -> None:
    for path in _python_files("application"):
        for module in imported_modules(path):
            assert not module.startswith("fsrs_core.adapters"), (
                f"{path} imports {module}; application must depend on ports"
            )
            assert not (imports_py_fsrs(module) or imports_native(module)), (
                f"{path} imports {module}; application must depend on the optimizer port"
            )


def _modules_in_fresh_interpreter(statement: str) -> set[str]:
    """Run one import in a clean interpreter and return its top-level modules."""
    script = (
        "import sys\n"
        f"{statement}\n"
        "print('\\n'.join(sorted({name.split('.')[0] for name in sys.modules})))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return set(completed.stdout.split())


def test_import_fsrs_core_does_not_import_py_fsrs() -> None:
    assert "fsrs" not in _modules_in_fresh_interpreter("import fsrs_core")


def test_importing_the_adapter_package_does_not_import_py_fsrs() -> None:
    assert "fsrs" not in _modules_in_fresh_interpreter("import fsrs_core.adapters.fsrs")
