"""The simulation surface is importable from its documented modules."""

from __future__ import annotations


def test_simulation_surface_imports() -> None:
    from fsrs_core.adapters.fsrs.simulation import RustSimulationEngine
    from fsrs_core.application import (
        ForecastService,
        SimulationService,
        elapsed_days,
    )
    from fsrs_core.domain import (
        ForecastRequest,
        RetentionComparison,
        RetentionRecommendation,
        SimulationProfile,
        SyntheticHistory,
        WorkloadForecast,
    )
    from fsrs_core.ports import SimulationEngine

    assert ForecastService is not None
    assert SimulationService is not None
    assert elapsed_days is not None
    assert SimulationEngine is not None
    assert RustSimulationEngine is not None
    assert ForecastRequest is not None
    assert SimulationProfile is not None
    assert WorkloadForecast is not None
    assert RetentionComparison is not None
    assert RetentionRecommendation is not None
    assert SyntheticHistory is not None
