"""Exception hierarchy for fsrs-core."""

from __future__ import annotations

from uuid import UUID


class FsrsCoreError(Exception):
    """Base class for all fsrs-core errors."""


class ValidationError(FsrsCoreError, ValueError):
    """Input violates a domain invariant."""


class InvalidSchedulerConfig(ValidationError):
    """The FSRS scheduler configuration is invalid."""


class InvalidRetention(ValidationError):
    """Desired retention must be strictly between 0 and 1."""


class InvalidTimezone(ValidationError):
    """The IANA timezone name could not be resolved."""


class CardNotFound(FsrsCoreError, LookupError):
    def __init__(self, card_id: UUID) -> None:
        super().__init__(f"Card not found: {card_id}")
        self.card_id = card_id


class PresetNotFound(FsrsCoreError, LookupError):
    def __init__(self, preset_id: UUID) -> None:
        super().__init__(f"Scheduling preset not found: {preset_id}")
        self.preset_id = preset_id


class SettingsNotFound(FsrsCoreError, LookupError):
    def __init__(self, user_id: UUID) -> None:
        super().__init__(f"User settings not found: {user_id}")
        self.user_id = user_id


class PresetInUse(ValidationError):
    def __init__(self, preset_id: UUID, card_count: int) -> None:
        super().__init__(f"Preset {preset_id} is still referenced by {card_count} card(s)")
        self.preset_id = preset_id
        self.card_count = card_count


class ConcurrencyConflict(FsrsCoreError):
    def __init__(self, expected_version: int, actual_version: int) -> None:
        super().__init__(
            f"Concurrency conflict: expected version {expected_version}, "
            f"found {actual_version}"
        )
        self.expected_version = expected_version
        self.actual_version = actual_version


class DailyLimitExceeded(FsrsCoreError):
    def __init__(self, kind: str, limit: int, count: int) -> None:
        super().__init__(f"Daily {kind} limit reached: {count}/{limit}")
        self.kind = kind
        self.limit = limit
        self.count = count


class DuplicateReview(FsrsCoreError):
    def __init__(self, log_id: UUID) -> None:
        super().__init__(f"Review log already exists: {log_id}")
        self.log_id = log_id


class InvalidReviewTime(ValidationError):
    """A review timestamp is naive or not normalizable to UTC."""


class ReplayMismatch(FsrsCoreError):
    """Stored review history does not reproduce the expected card state."""


class SchedulerEngineError(FsrsCoreError):
    """The underlying scheduler engine failed."""


class InsufficientReviewHistory(ValidationError):
    """There is not enough long-term review data to fit parameters.

    Raised by the optimizer adapter and service with the reference adapter's
    exact messages; callers turn it into a "skipped" outcome, not an error page.
    """


class OptimizerUnavailable(FsrsCoreError):
    """The native optimizer module is missing or failed to load."""


class SimulationError(ValidationError):
    """The simulation engine rejected the input or failed."""
