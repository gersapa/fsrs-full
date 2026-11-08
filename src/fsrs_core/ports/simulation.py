"""Aggregate simulation port.

The application layer depends on this protocol, never on the native module.
An `SrsSimulatorEngine` adapter can replace `RustSimulationEngine` later without
changing `ForecastService` or the DTOs.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.simulation import (
    SimulationProfile,
    SimulationRequest,
    SimulationSeries,
)


class SimulationEngine(Protocol):
    """Upstream FSRS-6 simulation math. Pure, no persistence."""

    def simulate(self, request: SimulationRequest) -> SimulationSeries: ...

    def expected_workload_seconds(self, request: SimulationRequest) -> float: ...

    def optimal_retention(self, request: SimulationRequest) -> float:
        """Unconstrained optimum in [0.70, 0.95]. May be slow."""
        ...

    def extract_profile(
        self,
        logs: Sequence[ReviewLog],
        *,
        day_cutoff: datetime,
        smooth: bool = True,
    ) -> SimulationProfile: ...
