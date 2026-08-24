from __future__ import annotations

from perf_benchmark.core.runtime import RequestOutcome, RequestSpec
from perf_benchmark.engine.runtime_types import CompletedAttempt
from perf_benchmark.engine.terminalization import (
    TerminalizationAction,
    TrialTerminalization,
)
from perf_benchmark.engine.trial import CandidateRef


def _completed() -> CompletedAttempt:
    candidate = CandidateRef("request", generation=2)
    spec = RequestSpec(
        "run",
        "trial",
        "logical",
        "attempt-1",
        "source",
        None,
        None,
        object(),
        1,
        0,
        0,
        {},
        0,
        2,
    )
    from perf_benchmark.core.runtime import RequestResult

    return CompletedAttempt(
        4,
        candidate,
        RequestResult(spec, RequestOutcome.CLIENT_ERROR, 0, 0, None, 1),
    )


def test_completed_attempt_wins_same_tick_boundary() -> None:
    completed = _completed()

    decision = TrialTerminalization.decide_tick(completed, boundary_reached=True)

    assert decision.action is TerminalizationAction.COMPLETE_ATTEMPT
    assert decision.completed == completed


def test_boundary_starts_drain_only_without_a_completed_attempt() -> None:
    decision = TrialTerminalization.decide_tick(None, boundary_reached=True)

    assert decision.action is TerminalizationAction.BEGIN_DRAIN


def test_retry_keeps_logical_identity_and_creates_new_attempt_identity() -> None:
    completed = _completed()
    terminalization = TrialTerminalization(iter(["attempt-2"]).__next__)

    retry = terminalization.retry(completed)

    assert retry.spec.request_id == completed.result.spec.request_id
    assert retry.spec.attempt_id == "attempt-2"
    assert retry.spec.attempt_ordinal == completed.result.spec.attempt_ordinal + 1
