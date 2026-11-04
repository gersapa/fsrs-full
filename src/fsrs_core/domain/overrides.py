"""Effective scheduling configuration after retention overrides."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .config import SchedulerConfig


class RetentionSource(StrEnum):
    CARD = "card"
    DECK = "deck"
    PRESET = "preset"


@dataclass(frozen=True, slots=True)
class EffectiveConfig:
    scheduler: SchedulerConfig
    retention_source: RetentionSource

    @property
    def desired_retention(self) -> float:
        return self.scheduler.desired_retention
