"""Pure Trial Progress Decision validation for the unified runtime loop."""

from __future__ import annotations

from dataclasses import dataclass

from perf_benchmark.core.events import SchedulerInvariantCode
from perf_benchmark.engine.trial import (
    AbortTrial,
    ActivateSession,
    AdmitRequest,
    AdvanceSession,
    CandidateRef,
    CandidateKind,
    CompleteRequest,
    DeferRequest,
    DispatchTurn,
    EndSession,
    RejectRequest,
    RetryRequest,
    SchedulingCommand,
    SchedulingSnapshot,
    SnapshotCause,
    ResolvedSchedulingPolicy,
    AttemptCompletionRef,
)


_CANDIDATE_COMMANDS = (
    ActivateSession,
    AdmitRequest,
    DeferRequest,
    RejectRequest,
    DispatchTurn,
)
_COMPLETION_COMMANDS = (CompleteRequest, RetryRequest, AdvanceSession, EndSession, AbortTrial)
_ALL_COMMANDS = _CANDIDATE_COMMANDS + _COMPLETION_COMMANDS


@dataclass(frozen=True, slots=True)
class TrialRuntimeView:
    """Immutable state supplied to a Trial Progress Decision."""

    cause: SnapshotCause
    now_ns: int
    in_flight: int
    active_sessions: int
    candidate: CandidateRef | None = None
    ready: tuple[CandidateRef, ...] = ()
    completion: AttemptCompletionRef | None = None

    def __post_init__(self) -> None:
        if min(self.now_ns, self.in_flight, self.active_sessions) < 0:
            raise ValueError("Trial runtime view counters must not be negative")
        object.__setattr__(self, "ready", tuple(self.ready))

    def snapshot(self) -> SchedulingSnapshot:
        return SchedulingSnapshot(
            self.cause,
            self.now_ns,
            self.in_flight,
            self.active_sessions,
            candidate=self.candidate,
            ready=self.ready,
            completion=self.completion,
        )


@dataclass(frozen=True, slots=True)
class TrialProgressDecision:
    """Policy command plus validation result; it never mutates runtime state."""

    command: SchedulingCommand
    invariant: SchedulerInvariantCode | None = None

    @property
    def valid(self) -> bool:
        return self.invariant is None


def decide_trial_progress(
    policy: ResolvedSchedulingPolicy,
    view: TrialRuntimeView,
) -> TrialProgressDecision:
    """Resolve and validate one transition from an immutable runtime view."""

    # TrialRuntimeView has the complete SchedulingSnapshot shape; passing it
    # directly keeps the decision seam allocation-neutral in the hot loop.
    command = policy.decide(view)
    return TrialProgressDecision(command, _invariant_for(view, command))


def _invariant_for(view: TrialRuntimeView, command: SchedulingCommand) -> SchedulerInvariantCode | None:
    if not isinstance(command, _ALL_COMMANDS):
        return SchedulerInvariantCode.UNKNOWN_COMMAND
    if view.cause is SnapshotCause.ATTEMPT_COMPLETION:
        if view.completion is None:
            return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
        allowed = (
            (CompleteRequest, RetryRequest)
            if view.completion.candidate.kind is CandidateKind.INDEPENDENT
            else (AdvanceSession, EndSession, RetryRequest, AbortTrial)
        )
        if not isinstance(command, allowed):
            return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
        return _completion_invariant(command, view.completion)
    if view.cause is SnapshotCause.INDEPENDENT_ADMISSION:
        if not isinstance(command, (AdmitRequest, DeferRequest, RejectRequest)):
            return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
        return _candidate_invariant(command, view.candidate)
    if isinstance(command, ActivateSession):
        if view.candidate is None or command.candidate != view.candidate:
            return _candidate_invariant(command, view.candidate or command.candidate)
        return None
    if isinstance(command, DispatchTurn):
        if command.candidate not in view.ready:
            if not view.ready:
                return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
            expected = view.ready[0]
            return _candidate_invariant(command, expected)
        return None
    return SchedulerInvariantCode.INCOMPATIBLE_CAUSE


def _candidate_invariant(
    command: object,
    expected: CandidateRef | None,
) -> SchedulerInvariantCode | None:
    candidate = getattr(command, "candidate", None)
    if not isinstance(candidate, CandidateRef) or expected is None:
        return SchedulerInvariantCode.UNKNOWN_COMMAND
    if (
        candidate.candidate_id != expected.candidate_id
        or candidate.kind is not expected.kind
        or candidate.session_id != expected.session_id
    ):
        return SchedulerInvariantCode.INELIGIBLE_CANDIDATE
    if candidate.generation != expected.generation:
        return SchedulerInvariantCode.STALE_GENERATION
    return None


def _completion_invariant(
    command: object,
    expected: AttemptCompletionRef | None,
) -> SchedulerInvariantCode | None:
    if not isinstance(command, _COMPLETION_COMMANDS):
        return SchedulerInvariantCode.UNKNOWN_COMMAND
    completion = getattr(command, "completion", None)
    if not isinstance(completion, AttemptCompletionRef) or expected is None:
        return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
    candidate_code = _candidate_invariant(
        AdmitRequest(completion.candidate), expected.candidate
    )
    if candidate_code is not None:
        return candidate_code
    if completion.attempt_id != expected.attempt_id:
        return SchedulerInvariantCode.INELIGIBLE_CANDIDATE
    if completion.generation != expected.generation:
        return SchedulerInvariantCode.STALE_GENERATION
    return None


__all__ = ["TrialProgressDecision", "TrialRuntimeView", "decide_trial_progress"]
