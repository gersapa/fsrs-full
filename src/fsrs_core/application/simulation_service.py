"""Thin application wrapper over the aggregate simulation port.

No persistence, no scheduling, no state: the service exists so application code
and the CLI can use the simulator without importing the adapter or `_native`.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.domain.simulation import (
    SimulationProfile,
    SimulationRequest,
    SimulationSeries,
)
from fsrs_core.ports.simulation import SimulationEngine


class SimulationService:
    def __init__(self, engine: SimulationEngine) -> None:
        self._engine = engine

    def simulate(self, request: SimulationRequest) -> SimulationSeries:
        return self._engine.simulate(request)

    def expected_workload_seconds(self, request: SimulationRequest) -> float:
        return self._engine.expected_workload_seconds(request)

    def optimal_retention(self, request: SimulationRequest) -> float:
        return self._engine.optimal_retention(request)

    def profile_from_logs(
        self,
        logs: Sequence[ReviewLog],
        *,
        day_cutoff: datetime,
        smooth: bool = True,
    ) -> SimulationProfile:
        return self._engine.extract_profile(
            logs, day_cutoff=day_cutoff, smooth=smooth
        )
