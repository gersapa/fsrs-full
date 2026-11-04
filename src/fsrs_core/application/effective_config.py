"""Resolve a card's effective scheduling configuration."""

from __future__ import annotations

from fsrs_core.domain.card import Card
from fsrs_core.domain.overrides import EffectiveConfig, RetentionSource
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.kernel.errors import InvalidRetention


class EffectiveConfigResolver:
    """Resolve desired retention: card override > deck/block override > preset.

    The deck override is supplied by the content module as a plain value; the
    scheduling core does not know about decks.
    """

    def resolve(
        self,
        preset: SchedulingPreset,
        card: Card,
        deck_retention_override: float | None = None,
    ) -> EffectiveConfig:
        if card.retention_override is not None:
            retention = card.retention_override
            source = RetentionSource.CARD
        elif deck_retention_override is not None:
            retention = deck_retention_override
            source = RetentionSource.DECK
        else:
            retention = preset.scheduler.desired_retention
            source = RetentionSource.PRESET

        if not 0 < retention < 1:
            raise InvalidRetention(retention)
        return EffectiveConfig(
            scheduler=preset.scheduler.with_retention(retention),
            retention_source=source,
        )
