from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from perf_benchmark.core.events import SchedulerInvariantCode
from perf_benchmark.core.runtime import RequestOutcome
from perf_benchmark.engine.kernel.trial import (
    AdmitRequest,
    AttemptCompletionRef,
    CandidateKind,
    CandidateRef,
    CompleteRequest,
    DispatchTurn,
    EndSession,
    SnapshotCause,
    SchedulingReason,
)
from perf_benchmark.engine.kernel.trial_progress import (
    TrialRuntimeView,
    decide_trial_progress,
)


class _Policy:
    def __init__(self, command) -> None:
        self.command = command
        self.snapshots = []

    def decide(self, snapshot):
        self.snapshots.append(snapshot)
        return self.command


def _candidate(name: str, generation: int = 0, kind: CandidateKind = CandidateKind.INDEPENDENT):
    return CandidateRef(name, generation=generation, kind=kind)


def test_trial_progress_view_is_immutable_and_normalizes_ready_candidates() -> None:
    candidate = _candidate("request")
    view = TrialRuntimeView(
        SnapshotCause.INDEPENDENT_ADMISSION,
        0,
        0,
        0,
        candidate=candidate,
        ready=[candidate],
    )

    assert view.ready == (candidate,)
    with pytest.raises(FrozenInstanceError):
        view.candidate = None


def test_independent_progress_returns_valid_typed_decision_without_mutation() -> None:
    candidate = _candidate("request")
    policy = _Policy(AdmitRequest(candidate))
    view = TrialRuntimeView(SnapshotCause.INDEPENDENT_ADMISSION, 1, 0, 0, candidate=candidate)

    decision = decide_trial_progress(policy, view)

    assert decision.valid
    assert decision.command == AdmitRequest(candidate)
    assert policy.snapshots[0].candidate == candidate


def test_progress_rejects_stale_candidates_and_completion_references() -> None:
    expected = _candidate("request", generation=3)
    stale = _candidate("request", generation=2)
    admission = decide_trial_progress(
        _Policy(AdmitRequest(stale)),
        TrialRuntimeView(SnapshotCause.INDEPENDENT_ADMISSION, 0, 0, 0, candidate=expected),
    )
    completion = AttemptCompletionRef(
        "logical", "attempt", 3, expected, RequestOutcome.SUCCESS
    )
    mismatch = decide_trial_progress(
        _Policy(CompleteRequest(completion)),
        TrialRuntimeView(
            SnapshotCause.ATTEMPT_COMPLETION,
            0,
            1,
            0,
            completion=AttemptCompletionRef(
                "logical", "other-attempt", 3, expected, RequestOutcome.SUCCESS
            ),
        ),
    )

    assert admission.invariant is SchedulerInvariantCode.STALE_GENERATION
    assert mismatch.invariant is SchedulerInvariantCode.INELIGIBLE_CANDIDATE


def test_session_progress_requires_a_ready_candidate() -> None:
    candidate = CandidateRef(
        "turn", generation=0, kind=CandidateKind.TURN, session_id="session"
    )
    view = TrialRuntimeView(SnapshotCause.SESSION_SELECTION, 0, 0, 1)

    decision = decide_trial_progress(_Policy(DispatchTurn(candidate)), view)

    assert decision.invariant is SchedulerInvariantCode.INCOMPATIBLE_CAUSE


def test_session_completion_rejects_independent_terminal_command() -> None:
    candidate = _candidate("turn", kind=CandidateKind.TURN)
    completion = AttemptCompletionRef(
        "logical",
        "attempt",
        0,
        candidate,
        RequestOutcome.SUCCESS,
    )

    decision = decide_trial_progress(
        _Policy(CompleteRequest(completion)),
        TrialRuntimeView(
            SnapshotCause.ATTEMPT_COMPLETION,
            0,
            1,
            1,
            completion=completion,
            active_session_ids=("session",),
        ),
    )

    assert decision.invariant is SchedulerInvariantCode.INCOMPATIBLE_CAUSE


def test_session_completion_accepts_session_terminal_command() -> None:
    candidate = CandidateRef(
        "turn", generation=0, kind=CandidateKind.TURN, session_id="session"
    )
    completion = AttemptCompletionRef(
        "logical",
        "attempt",
        0,
        candidate,
        RequestOutcome.SUCCESS,
    )

    decision = decide_trial_progress(
        _Policy(EndSession(completion, SchedulingReason.COMPLETED)),
        TrialRuntimeView(
            SnapshotCause.ATTEMPT_COMPLETION,
            0,
            1,
            1,
            completion=completion,
            active_session_ids=("session",),
        ),
    )

    assert decision.valid
