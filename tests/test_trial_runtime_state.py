from __future__ import annotations

from dataclasses import FrozenInstanceError, fields
import asyncio

import pytest

from perf_benchmark.core.models import (
    ChatInput,
    ConversationTraceRef,
    IndependentRequest,
    Message,
    RequestTemplate,
    Turn,
)
from perf_benchmark.core.runtime import (
    RequestLifecycleState,
    RequestOutcome,
    RequestResult,
    RequestSpec,
)
from perf_benchmark.engine.runtime_state import (
    IndependentBoundsError,
    IndependentTrialState,
    RequestLifecycleDriver,
    SessionTrialState,
)
from perf_benchmark.engine.trial import TrialLimits


def _unit(unit_id: str, serialized_bytes: int) -> IndependentRequest:
    return IndependentRequest(
        unit_id=unit_id,
        request=RequestTemplate(
            source_request_id=f"source-{unit_id}",
            input=ChatInput(messages=(Message("user", unit_id),)),
            expected_input_tokens=1,
            max_output_tokens=1,
        ),
        serialized_bytes=serialized_bytes,
    )


def _trace(unit_id: str, serialized_bytes: int, *, turn_count: int = 2):
    return ConversationTraceRef(
        unit_id=unit_id,
        session_key=f"key-{unit_id}",
        user_key=None,
        turn_count=turn_count,
        historical_started_at=None,
        serialized_bytes=serialized_bytes,
    )


def _turn(unit_id: str, ordinal: int) -> Turn:
    return Turn(
        turn_id=f"{unit_id}-turn-{ordinal}",
        ordinal=ordinal,
        request=RequestTemplate(
            source_request_id=f"source-{unit_id}-{ordinal}",
            input=ChatInput(messages=(Message("user", str(ordinal)),)),
            expected_input_tokens=1,
            max_output_tokens=1,
        ),
    )


def test_independent_state_owns_defer_transition_bounds_and_frozen_snapshot() -> None:
    transitions = []
    state = IndependentTrialState(
        limits=TrialLimits(1, 0, 2, 1_000, 0),
        origin_ns=0,
        boundary_ns=100,
    )

    state.buffer((_unit("one", 600),))
    admission = state.begin_admission(
        request_id="logical-one",
        lifecycle_observer=lambda _request_id, _previous, current: transitions.append(current),
    )
    state.defer(admission, due_ns=50, now_ns=0)
    with pytest.raises(OverflowError):
        state.buffer((_unit("two", 500),))
    state.activate_due(50)

    snapshot = state.final_snapshot()
    assert transitions == [
        RequestLifecycleState.READY,
        RequestLifecycleState.ADMISSION_PENDING,
        RequestLifecycleState.DEFERRED,
        RequestLifecycleState.READY,
    ]
    assert snapshot.max_buffered_units == 1
    assert snapshot.max_buffered_mb == pytest.approx(600 / (1024 * 1024))
    assert snapshot.remaining_timer_references == 0
    assert {item.name for item in fields(snapshot)}.isdisjoint(
        {"buffered", "deferred", "attempt_refs", "tasks", "queue", "heap", "cursor"}
    )
    with pytest.raises(FrozenInstanceError):
        snapshot.total = 1


@pytest.mark.asyncio
async def test_independent_state_releases_attempt_and_pending_references_on_cleanup() -> None:
    transitions = []
    state = IndependentTrialState(
        limits=TrialLimits(1, 0, 2, 1_000, 0),
        origin_ns=0,
        boundary_ns=None,
    )
    state.buffer((_unit("admitted", 400), _unit("deferred", 300)))

    admitted = state.begin_admission(
        request_id="logical-admitted",
        lifecycle_observer=lambda request_id, _previous, current: transitions.append(
            (request_id, current)
        ),
    )
    state.admit(admitted)
    blocker = asyncio.Event()
    task = asyncio.create_task(blocker.wait())
    state.register_attempt(task, admitted.candidate)

    deferred = state.begin_admission(
        request_id="logical-deferred",
        lifecycle_observer=lambda request_id, _previous, current: transitions.append(
            (request_id, current)
        ),
    )
    state.defer(deferred, due_ns=100, now_ns=0)

    before = state.final_snapshot()
    assert before.max_in_flight == before.remaining_attempt_tasks == 1
    assert before.max_timer_references == before.remaining_timer_references == 1

    expired = state.expire_pending()
    state.release_expired()
    await state.cancel_attempts()

    assert [(item.request_id, item.source_request_id) for item in expired] == [
        ("logical-deferred", "source-deferred")
    ]
    assert transitions[-1] == ("logical-deferred", RequestLifecycleState.EXPIRED)
    assert task.cancelled()
    after = state.final_snapshot()
    assert after.remaining_attempt_tasks == after.remaining_timer_references == 0


def test_request_lifecycle_driver_owns_physical_attempt_transitions() -> None:
    transitions = []
    lifecycle = RequestLifecycleDriver(
        "logical-one",
        lambda _request_id, _previous, current: transitions.append(current),
    )

    lifecycle.prepare()
    lifecycle.scheduled()
    lifecycle.in_flight()
    lifecycle.streaming()
    lifecycle.terminal(RequestOutcome.SUCCESS)

    assert transitions == [
        RequestLifecycleState.READY,
        RequestLifecycleState.ADMISSION_PENDING,
        RequestLifecycleState.ADMITTED,
        RequestLifecycleState.SCHEDULED,
        RequestLifecycleState.IN_FLIGHT,
        RequestLifecycleState.STREAMING,
        RequestLifecycleState.SUCCEEDED,
    ]


@pytest.mark.asyncio
async def test_independent_state_enforces_attempt_bound_and_releases_after_terminal_fact() -> None:
    state = IndependentTrialState(
        limits=TrialLimits(1, 0, 2, 1_000, 0),
        origin_ns=0,
        boundary_ns=None,
    )
    state.buffer((_unit("complete", 300), _unit("reject", 300)))
    admission = state.begin_admission(request_id="logical-complete")
    state.admit(admission)
    spec = RequestSpec(
        "run",
        "trial",
        admission.request_id,
        "attempt-one",
        admission.unit.request.source_request_id,
        None,
        None,
        admission.unit.request.input,
        1,
    )
    result = RequestResult(spec, RequestOutcome.SUCCESS, 0, 0, None, 1)
    task = asyncio.create_task(asyncio.sleep(0, result=result))
    attempt = state.register_attempt(task, admission.candidate)
    overflow = asyncio.create_task(asyncio.sleep(0, result=result))
    with pytest.raises(IndependentBoundsError):
        state.register_attempt(overflow, admission.candidate)
    overflow.cancel()
    await asyncio.gather(overflow, return_exceptions=True)
    await task

    assert state.final_snapshot().remaining_attempt_tasks == 1
    state.complete_attempt(attempt, result)
    assert state.final_snapshot().remaining_attempt_tasks == 0

    rejected = state.begin_admission(request_id="logical-reject")
    terminal = state.reject(rejected)
    assert terminal.request_id == "logical-reject"
    assert state.pending_count == 1
    state.release_rejected(rejected)
    assert state.pending_count == 0


@pytest.mark.asyncio
async def test_session_state_owns_ordered_turn_and_terminal_reference_transitions() -> None:
    state = SessionTrialState(
        limits=TrialLimits(1, 1, 2, 1_000, 1_000),
        origin_ns=0,
        boundary_ns=None,
    )
    state.buffer((_trace("conversation", 400),))

    activation = state.activate("session-one", skip_first_turn=False, max_request_turns=None)
    with pytest.raises(ValueError, match="ordered Turn"):
        state.ready_turn(activation.session_id, _turn("conversation", 1))
    first = state.ready_turn(activation.session_id, _turn("conversation", 0))
    with pytest.raises(ValueError, match="already pending"):
        state.ready_turn(activation.session_id, _turn("conversation", 0))
    dispatch = state.begin_turn(first)
    state.prepare_request(
        dispatch.session_id,
        dispatch.turn.request.input,
        request_id="logical-one",
    )
    blocker = asyncio.Event()
    task = asyncio.create_task(blocker.wait())
    attempt = state.register_attempt(task, first)

    assert state.view().in_flight == 1
    with pytest.raises(ValueError, match="in-flight Turn"):
        state.ready_turn(activation.session_id, _turn("conversation", 1))
    with pytest.raises(ValueError, match="in-flight Turn"):
        state.advance_turn(activation.session_id, _turn("conversation", 1))

    blocker.set()
    await task
    state.release_attempt(attempt)
    state.record_turn_success(activation.session_id)
    with pytest.raises(ValueError, match="ordered Turn"):
        state.advance_turn(activation.session_id, _turn("conversation", 2))
    second = state.advance_turn(activation.session_id, _turn("conversation", 1))
    state.schedule_turn(second, due_ns=50)
    assert state.activate_due(49) == ()
    assert state.activate_due(50) == (second,)

    state.retain_permit_turn(second)
    terminal = state.terminate_session(activation.session_id, succeeded=True)
    snapshot = state.final_snapshot()
    assert terminal.turns_completed == 1
    assert snapshot.sessions_started == snapshot.sessions_completed == 1
    assert snapshot.max_active_sessions == 1
    assert snapshot.max_in_flight == 1
    assert snapshot.remaining_attempt_tasks == 0
    assert snapshot.remaining_timer_references == 0
    assert snapshot.remaining_session_references == 0
    assert {item.name for item in fields(snapshot)}.isdisjoint(
        {"active", "ready", "thinking", "attempt_refs", "tasks", "queue", "heap"}
    )


def test_immediately_completed_session_preserves_active_high_water_semantics() -> None:
    state = SessionTrialState(
        limits=TrialLimits(1, 1, 1, 1_000, 1_000),
        origin_ns=0,
        boundary_ns=None,
    )
    state.buffer((_trace("conversation", 400, turn_count=1),))

    activation = state.activate(
        "session-one", skip_first_turn=True, max_request_turns=None
    )
    state.terminate_session(activation.session_id, succeeded=True)

    snapshot = state.final_snapshot()
    assert snapshot.sessions_started == snapshot.sessions_completed == 1
    assert snapshot.max_active_sessions == 0
    assert snapshot.remaining_session_references == 0
