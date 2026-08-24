"""Pure terminalization decisions shared by the unified Trial runtime."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from perf_benchmark.engine.runtime_types import CompletedAttempt
from perf_benchmark.retry import IndependentRetry, next_independent_attempt


class TerminalizationAction(str, Enum):
    COMPLETE_ATTEMPT = "complete-attempt"
    BEGIN_DRAIN = "begin-drain"
    CONTINUE_PROGRESS = "continue-progress"


@dataclass(frozen=True, slots=True)
class TerminalizationDecision:
    action: TerminalizationAction
    completed: CompletedAttempt | None = None

    def __post_init__(self) -> None:
        if self.action is TerminalizationAction.COMPLETE_ATTEMPT and self.completed is None:
            raise ValueError("completion terminalization requires a completed Attempt")
        if self.action is not TerminalizationAction.COMPLETE_ATTEMPT and self.completed is not None:
            raise ValueError("only completion terminalization may carry a completed Attempt")


class TrialTerminalization:
    """Own immutable precedence and identity rules; async cleanup stays with LoadEngine."""

    def __init__(self, id_factory: Callable[[], str]) -> None:
        self._id_factory = id_factory

    @staticmethod
    def decide_tick(
        completed: CompletedAttempt | None,
        boundary_reached: bool,
    ) -> TerminalizationDecision:
        # A settled Attempt wins over a same-tick boundary or timer.
        if completed is not None:
            return TerminalizationDecision(TerminalizationAction.COMPLETE_ATTEMPT, completed)
        if boundary_reached:
            return _DRAIN_DECISION
        return _CONTINUE_DECISION

    def retry(self, attempt: CompletedAttempt) -> IndependentRetry:
        return next_independent_attempt(
            attempt.candidate,
            attempt.result.spec,
            self._id_factory(),
        )


__all__ = [
    "TerminalizationAction",
    "TerminalizationDecision",
    "TrialTerminalization",
]


_DRAIN_DECISION = TerminalizationDecision(TerminalizationAction.BEGIN_DRAIN)
_CONTINUE_DECISION = TerminalizationDecision(TerminalizationAction.CONTINUE_PROGRESS)
