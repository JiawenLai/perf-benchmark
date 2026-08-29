from __future__ import annotations

from types import SimpleNamespace

import pytest

from perf_benchmark.core.events import RequestAdmissionTerminated, SessionFailed
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.engine.kernel.runtime_types import (
    CompletedAttempt,
    IndependentTerminal,
    RuntimeCleanup,
    SessionTerminal,
)
from perf_benchmark.engine.support.events import EventPublisher
from perf_benchmark.engine.kernel.terminalization import (
    TerminalizationAction,
    TrialTerminalization,
)
from perf_benchmark.engine.kernel.trial import CandidateRef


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
    return CompletedAttempt(
        4,
        candidate,
        RequestResult(spec, RequestOutcome.CLIENT_ERROR, 0, 0, None, 1),
    )


async def _publish_result(*_args, **_kwargs):
    return None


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

    terminalization = TrialTerminalization(
        iter(["attempt-2"]).__next__, EventPublisher(lambda _event: None), _publish_result
    )

    retry = terminalization.retry(completed)

    assert retry.spec.request_id == completed.result.spec.request_id
    assert retry.spec.attempt_id == "attempt-2"
    assert retry.spec.attempt_ordinal == completed.result.spec.attempt_ordinal + 1


async def test_idle_session_is_removed_before_terminal_fact_publication() -> None:
    published = []

    def fail_after_recording(event):
        published.append(event)
        raise OSError("sink failed")

    class Runtime:
        idle_session_terminals = (SessionTerminal("session", 2),)
        terminated = []

        def terminate_session(self, session_id, *, succeeded):
            self.terminated.append((session_id, succeeded))

    runtime = Runtime()
    terminalization = TrialTerminalization(
        lambda: "id", EventPublisher(fail_after_recording), _publish_result
    )

    with pytest.raises(OSError, match="sink failed"):
        await terminalization.expire_idle_sessions(
            SimpleNamespace(run_id="run", trial_id="trial"), runtime
        )

    assert runtime.terminated == [("session", False)]
    assert [type(event.payload) for event in published] == [SessionFailed]


async def test_cleanup_request_publication_failure_does_not_mask_primary_error() -> None:
    published = []

    def fail_after_recording(event):
        published.append(event)
        raise OSError("sink failed")

    terminalization = TrialTerminalization(
        lambda: "id", EventPublisher(fail_after_recording), _publish_result
    )
    primary = RuntimeError("execution failed")
    cleanup = RuntimeCleanup(
        (IndependentTerminal("request", "source"),), (), (), SimpleNamespace()
    )

    await terminalization.cleanup(
        SimpleNamespace(run_id="run", trial_id="trial"), object(), cleanup, primary
    )

    assert [type(event.payload) for event in published] == [RequestAdmissionTerminated]
    assert primary.__notes__ == ["Trial cleanup request-terminal failed: OSError"]
