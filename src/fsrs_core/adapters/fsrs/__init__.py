"""FSRS adapters.

Only this package may import ``fsrs`` (py-fsrs) or ``fsrs_core._native``; see
``tests/architecture/test_import_boundaries.py``.

* :class:`PyFsrsEngine` -- the shipping engine, an alias of
  :class:`fsrs_core.adapters.fsrs.engine.RustFsrsEngine`. The name is kept because
  the consumer app imports it from ``fsrs_core.adapters.fsrs.engine``.
* :class:`fsrs_core.adapters.fsrs.reference_engine.ReferencePyFsrsEngine` -- the
  previous py-fsrs implementation, for parity runs only. It is deliberately *not*
  re-exported here so that importing this package never imports py-fsrs.
* :class:`fsrs_core.adapters.fsrs.optimizer.RustOptimizer` -- the parameter
  optimizer, backed by the same native module.
* :class:`fsrs_core.adapters.fsrs.simulation.RustSimulationEngine` -- the
  aggregate simulator, backed by the same native module.
"""

from .engine import PyFsrsEngine, RustFsrsEngine
from .simulation import RustSimulationEngine

__all__ = ["PyFsrsEngine", "RustFsrsEngine", "RustSimulationEngine"]
