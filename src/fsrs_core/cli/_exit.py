"""Process exit codes shared by the ``fsrs-full`` commands.

The first four are the documented contract (``AGENTS.md`` S5); ``EXIT_MISMATCH``
covers the two verification commands, which succeed or find a difference rather
than failing on input or on the data being too sparse.
"""

from __future__ import annotations

from typing import Final

EXIT_OK: Final = 0
EXIT_INSUFFICIENT_HISTORY: Final = 1
EXIT_INVALID_INPUT: Final = 2
EXIT_MODULE_MISSING: Final = 3
EXIT_MISMATCH: Final = 4
