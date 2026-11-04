"""Opaque identifier types used across the scheduling core."""

from __future__ import annotations

from typing import NewType
from uuid import UUID

UserId = NewType("UserId", UUID)
CardId = NewType("CardId", UUID)
ReviewLogId = NewType("ReviewLogId", UUID)
PresetId = NewType("PresetId", UUID)
