"""Replay stored review history through the engine."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta

from fsrs_core.domain.card import Card
from fsrs_core.domain.preset import SchedulingPreset
from fsrs_core.domain.review_log import ReviewLog
from fsrs_core.kernel.enums import Rating, State
from fsrs_core.kernel.errors import ReplayMismatch
from fsrs_core.kernel.study_calendar import StudyCalendar
from fsrs_core.ports.scheduler_engine import SchedulerEngine

from .due_policy import apply_due_policy
from .effective_config import EffectiveConfigResolver


def _state_matches(
    card: Card,
    *,
    state: State,
    step: int | None,
    stability: float | None,
    difficulty: float | None,
) -> bool:
    if card.state is not state or card.step != step:
        return False
    if stability is None or card.stability is None:
        if stability is not card.stability:
            return False
    elif abs(card.stability - stability) > 1e-9:
        return False
    if difficulty is None or card.difficulty is None:
        return difficulty is card.difficulty
    return abs(card.difficulty - difficulty) <= 1e-9


class ReviewReplayer:
    """Rebuild a card by replaying its logs.

    The engine is fed each log's stored ``elapsed_engine_days`` so a replay does
    not depend on the user's current timezone or on wall-clock elapsed time.
    Replays never call ``Scheduler.reschedule_card``.
    """

    def replay(
        self,
        card: Card,
        logs: Sequence[ReviewLog],
        preset: SchedulingPreset,
        engine: SchedulerEngine,
        resolver: EffectiveConfigResolver,
        *,
        deck_retention_override: float | None = None,
        verify: bool = True,
        fuzzing: bool = False,
        ordered: bool = False,
    ) -> Card:
        """Replay logs into a card.

        ``verify`` checks each recomputed pre-state against the stored log; set it
        to False when replaying under changed parameters. ``fuzzing`` is passed to
        the engine; reschedule deliberately uses False for deterministic results.
        ``ordered`` says the caller already sorted by
        ``(review_time, sequence, id)``; the default keeps the public method safe.
        """
        sequence = (
            list(logs)
            if ordered
            else sorted(logs, key=lambda log: (log.review_time, log.sequence, log.id))
        )
        if not sequence:
            return card

        first = sequence[0]
        for log in sequence:
            if log.user_id != card.user_id or log.card_id != card.id:
                raise ReplayMismatch("review log does not belong to this card")

        if first.state_before is State.NEW:
            history = Card.new(
                card.user_id,
                card.preset_id,
                first.review_time,
                card_id=card.id,
                retention_override=card.retention_override,
            )
        else:
            history = Card(
                id=card.id,
                user_id=card.user_id,
                preset_id=card.preset_id,
                state=first.state_before,
                step=first.step_before,
                stability=first.stability_before,
                difficulty=first.difficulty_before,
                due=first.review_time,
                last_review=first.review_time - timedelta(hours=1),
                created_at=first.review_time,
                updated_at=first.review_time,
                reps=1,
                lapses=0,
                retention_override=card.retention_override,
                version=card.version,
            )

        effective = resolver.resolve(preset, history, deck_retention_override)
        calendars: dict[tuple[str, int], StudyCalendar] = {}

        for log in sequence:
            if verify and not _state_matches(
                history,
                state=log.state_before,
                step=log.step_before,
                stability=log.stability_before,
                difficulty=log.difficulty_before,
            ):
                raise ReplayMismatch(
                    f"history diverges at review {log.id}: "
                    f"{history.state.name}/{history.step} != "
                    f"{log.state_before.name}/{log.step_before}"
                )
            outcome = engine.review(
                history,
                log.rating,
                log.review_time,
                log.elapsed_study_days,
                log.elapsed_engine_days,
                effective.scheduler,
                duration_ms=log.duration_ms,
                fuzzing=fuzzing,
            )
            calendar_key = (log.timezone, log.day_start_hour)
            calendar = calendars.get(calendar_key)
            if calendar is None:
                calendar = StudyCalendar.from_timezone(
                    log.timezone, log.day_start_hour
                )
                calendars[calendar_key] = calendar
            due = apply_due_policy(outcome, calendar, log.review_time)
            history = replace(
                history,
                state=outcome.state_after,
                step=outcome.step_after,
                stability=outcome.stability_after,
                difficulty=outcome.difficulty_after,
                due=due,
                last_review=log.review_time,
                updated_at=log.review_time,
                reps=history.reps + 1,
                lapses=history.lapses
                + (1 if log.rating is Rating.AGAIN and log.state_before is State.REVIEW else 0),
            )
        # Preserve the current card's counters when they are ahead of the stored
        # history (imported/truncated histories); otherwise the replay itself is
        # the source of truth.
        reps = max(card.reps, len(sequence))
        return replace(
            history,
            reps=reps,
            lapses=min(card.lapses, reps),
            created_at=card.created_at,
            version=card.version,
        )
