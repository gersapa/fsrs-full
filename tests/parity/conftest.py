"""Pytest options for the parity suite.

Registered here (not in ``pyproject.toml``) so the option only exists while the
parity tests are being collected.
"""

from __future__ import annotations

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--write-golden",
        action="store_true",
        default=False,
        help="Regenerate the scheduler parity golden fixture (slow).",
    )
