"""Trial terminal precedence, identity, cleanup, and terminal fact publication."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import asyncio
from typing import Awaitable, Callable

from perf_benchmark.core.events import (
    AdmissionTerminalOutcome,
    AdmissionTerminationReason,
    RequestAdmissionTerminated,
    SessionFailed,
)
from perf_benchmark.core.runtime import DrainTimeoutError
from perf_benchmark.engine.support.events import EventPublisher
from perf_benchmark.engine.kernel.runtime_types import CompletedAttempt
from perf_benchmark.engine.policies.retry import IndependentRetry, next_independent_attempt


class TerminalizationAction(str, Enum):
    COMPLETE_ATTEMPT = "complete-attempt"
    BEGIN_DRAIN = "begin-drain"


class SchedulerInvariantError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class TerminalizationDecision:
    action: TerminalizationAction
    completed: CompletedAttempt | None = None


class TrialTerminalization:
    # Own Trial precedence, identity, cleanup, and terminal fact publication.

    def __init__(
        self,
        id_factory: Callable[[], str],
        publisher: EventPublisher,
        publish_result: Callable[..., Awaitable[None]],
    ) -> None:
        self._id_factory = id_factory
        self._publisher = publisher
        self._publish_result = publish_result

    @staticmethod
    def decide_tick(
        completed: CompletedAttempt | None,
        boundary_reached: bool,
    ) -> TerminalizationDecision:
        # A settled Attempt wins over a same-tick boundary or timer.
        if completed is not None:
            return TerminalizationDecision(TerminalizationAction.COMPLETE_ATTEMPT, completed)
        if not boundary_reached:
            raise ValueError("terminalization requires a completion or Trial boundary")
        return _DRAIN_DECISION

    def retry(self, attempt: CompletedAttempt) -> IndependentRetry:
        return next_independent_attempt(
            attempt.candidate,
            attempt.result.spec,
            self._id_factory(),
        )

    async def record_and_publish(
        self, trial, runtime, result, *, record_before_publish: bool = True
    ) -> None:
        if record_before_publish:
            runtime.record_result(result)
        await self._publish_result(trial.run_id, trial.trial_id, result)

    async def expire_idle_sessions(self, trial, runtime) -> None:
        for terminal in runtime.idle_session_terminals:
            await self.expire_session(trial, runtime, terminal)

    async def expire_session(self, trial, runtime, terminal) -> None:
        runtime.terminate_session(terminal.session_id, succeeded=False)
        await self._publisher.publish(
            trial.run_id,
            trial.trial_id,
            SessionFailed(terminal.session_id, terminal.turns_completed, "duration_exhausted"),
        )

    async def expire_requests(
        self,
        trial,
        terminals,
        reason: AdmissionTerminationReason,
        *,
        primary_error: BaseException | None = None,
    ) -> None:
        first_error = None
        for terminal in terminals:
            try:
                await self._publisher.publish(
                    trial.run_id,
                    trial.trial_id,
                    RequestAdmissionTerminated(
                        terminal.request_id,
                        terminal.source_request_id,
                        AdmissionTerminalOutcome.EXPIRED,
                        reason.value,
                    ),
                )
            except BaseException as error:
                if first_error is None:
                    first_error = error
        if first_error is None:
            return
        if primary_error is None:
            raise first_error
        self._annotate(primary_error, first_error, "request-terminal")

    async def cleanup(self, trial, runtime, cleanup, primary_error: BaseException) -> None:
        for attempt in cleanup.attempts:
            if attempt.error is not None:
                self._annotate(primary_error, attempt.error, f"attempt-{attempt.dispatch_sequence}")
            elif not attempt.cancelled and attempt.result is not None:
                try:
                    await self.record_and_publish(trial, runtime, attempt.result)
                except BaseException as error:
                    self._annotate(primary_error, error, f"attempt-fact-{attempt.dispatch_sequence}")
        session_code, request_reason = self._cleanup_codes(primary_error)
        for terminal in cleanup.sessions:
            try:
                await self._publisher.publish(
                    trial.run_id,
                    trial.trial_id,
                    SessionFailed(terminal.session_id, terminal.turns_completed, session_code),
                )
            except BaseException as error:
                self._annotate(primary_error, error, "session-terminal")
        await self.expire_requests(
            trial,
            cleanup.expired,
            request_reason,
            primary_error=primary_error,
        )

    @staticmethod
    def _cleanup_codes(
        error: BaseException,
    ) -> tuple[str, AdmissionTerminationReason]:
        if isinstance(error, asyncio.CancelledError):
            return "trial_cancelled", AdmissionTerminationReason.TRIAL_CANCELLED
        if isinstance(error, SchedulerInvariantError):
            return "scheduler_invariant", AdmissionTerminationReason.SCHEDULER_INVARIANT
        if isinstance(error, DrainTimeoutError):
            return "drain_timeout", AdmissionTerminationReason.TRIAL_FAILED
        return "trial_failed", AdmissionTerminationReason.TRIAL_FAILED

    @staticmethod
    def _annotate(primary_error: BaseException, cleanup_error: BaseException, stage: str) -> None:
        note = f"Trial cleanup {stage} failed: {type(cleanup_error).__name__}"
        if add_note := getattr(primary_error, "add_note", None):
            add_note(note)
            return
        diagnostic = RuntimeError(note)
        diagnostic.__context__ = primary_error.__context__
        primary_error.__context__ = diagnostic


__all__ = [
    "TerminalizationAction",
    "TerminalizationDecision",
    "SchedulerInvariantError",
    "TrialTerminalization",
]


_DRAIN_DECISION = TerminalizationDecision(TerminalizationAction.BEGIN_DRAIN)
