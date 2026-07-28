from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from perf_benchmark.core.events import (
    QueueSampled,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
)
from perf_benchmark.core.models import (
    ChatInput,
    ConversationTraceRef,
    Message,
    RequestTemplate,
    SessionErrorAction,
    Turn,
)
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    ArrivalGapApproximationThinkTime,
    ContextState,
    FixedActiveSessionsController,
    FixedThinkTime,
    RecordedCompletionGapThinkTime,
    RecordedContextPolicy,
    SessionErrorPolicy,
    ZeroThinkTime,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0

    def monotonic_ns(self) -> int:
        return self.now

    async def sleep_until(self, due_ns: int) -> None:
        self.now = max(self.now, due_ns)
        await asyncio.sleep(0)


class SessionCursor:
    def __init__(self, session_count: int, turns: int = 2) -> None:
        self.units = []
        self.turns = {}
        self.fetched_turns: list[tuple[str, int]] = []
        for session_index in range(session_count):
            unit_id = f"unit-{session_index}"
            self.units.append(
                ConversationTraceRef(
                    unit_id=unit_id,
                    session_key=f"session-key-{session_index}",
                    user_key=f"user-{session_index}",
                    turn_count=turns,
                    historical_started_at=datetime.fromtimestamp(session_index, tz=timezone.utc),
                )
            )
            for ordinal in range(turns):
                self.turns[(unit_id, ordinal)] = Turn(
                    turn_id=f"{unit_id}-turn-{ordinal}",
                    ordinal=ordinal,
                    request=RequestTemplate(
                        source_request_id=f"{unit_id}-request-{ordinal}",
                        input=ChatInput(
                            messages=(Message("user", f"question-{session_index}-{ordinal}"),)
                        ),
                        expected_input_tokens=1,
                        max_output_tokens=1,
                    ),
                )
        self.position = 0

    def fetch_units(self, max_units: int, max_bytes: int):
        result = self.units[self.position : self.position + max_units]
        self.position += len(result)
        return result

    def fetch_turn(self, unit_id: str, ordinal: int) -> Turn:
        self.fetched_turns.append((unit_id, ordinal))
        return self.turns[(unit_id, ordinal)]

    def exhausted(self) -> bool:
        return self.position == len(self.units)


class SessionClient:
    def __init__(self, clock: FakeClock, fail_turns: set[str] | None = None) -> None:
        self.clock = clock
        self.fail_turns = fail_turns or set()
        self.calls = []
        self.specs = []
        self.in_flight_sessions: set[str] = set()
        self.duplicate_session_flights = 0

    async def execute(self, spec, observer):
        self.specs.append(spec)
        if spec.session_id in self.in_flight_sessions:
            self.duplicate_session_flights += 1
        self.in_flight_sessions.add(spec.session_id)
        messages = spec.input.messages
        self.calls.append(
            (
                spec.session_id,
                spec.turn_id,
                self.clock.now,
                tuple((m.role, m.content) for m in messages),
            )
        )
        await asyncio.sleep(0)
        self.in_flight_sessions.remove(spec.session_id)
        success = spec.turn_id not in self.fail_turns
        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS if success else RequestOutcome.CLIENT_ERROR,
            scheduled_offset_ns=self.clock.now,
            started_offset_ns=self.clock.now,
            first_output_offset_ns=self.clock.now if success else None,
            completed_offset_ns=self.clock.now,
            completion_tokens=1 if success else 0,
            generated_text=f"answer-{spec.turn_id}" if success else "",
            error_code=None if success else "forced_failure",
        )


class FailOnceSessionClient(SessionClient):
    def __init__(self, clock: FakeClock) -> None:
        super().__init__(clock)
        self.failed_once = set()

    async def execute(self, spec, observer):
        if spec.turn_id not in self.failed_once:
            self.failed_once.add(spec.turn_id)
            self.fail_turns.add(spec.turn_id)
        else:
            self.fail_turns.discard(spec.turn_id)
        return await super().execute(spec, observer)


class StaticFirstTurnState:
    def load(self, unit_id: str) -> str:
        return f"warm-answer-{unit_id}"


def _engine(client, clock):
    events = []
    ids = iter(f"id-{index}" for index in range(10_000))
    engine = LoadEngine(
        client,
        EventPublisher(events.append, id_factory=lambda: next(ids)),
        id_factory=lambda: next(ids),
        clock=clock,
    )
    return engine, events


@pytest.mark.asyncio
async def test_fixed_active_sessions_are_serial_with_think_time_and_replacement() -> None:
    clock = FakeClock()
    client = SessionClient(clock)
    engine, events = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=3, turns=2),
        controller=FixedActiveSessionsController(
            active_sessions=2,
            max_in_flight=2,
            think_time=FixedThinkTime(seconds=1),
            context=RecordedContextPolicy(),
        ),
    )

    assert result.total == result.succeeded == 6
    assert result.sessions_started == result.sessions_completed == 3
    assert result.sessions_failed == 0
    assert result.max_active_sessions == 2
    assert client.duplicate_session_flights == 0
    assert len([e for e in events if isinstance(e.payload, SessionStarted)]) == 3
    assert len([e for e in events if isinstance(e.payload, SessionCompleted)]) == 3
    samples = [event.payload for event in events if isinstance(event.payload, QueueSampled)]
    assert samples[0] == QueueSampled(0, 2, 2, 0)
    assert all(0 <= item.ready_count <= item.active_session_count <= 2 for item in samples)
    assert all(0 <= item.in_flight_count <= 2 for item in samples)
    by_session = {}
    for session_id, turn_id, sent_at, _messages in client.calls:
        by_session.setdefault(session_id, []).append((turn_id, sent_at))
    assert all(turns[1][1] - turns[0][1] >= 1_000_000_000 for turns in by_session.values())


@pytest.mark.asyncio
async def test_recorded_context_sends_each_logged_snapshot_unchanged() -> None:
    clock = FakeClock()
    client = SessionClient(clock)
    engine, _ = _engine(client, clock)

    await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=1, turns=2),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=RecordedContextPolicy(),
        ),
    )

    assert client.calls[0][3] == (("user", "question-0-0"),)
    assert client.calls[1][3] == (("user", "question-0-1"),)


@pytest.mark.asyncio
async def test_append_actual_output_is_explicit_context_policy() -> None:
    clock = FakeClock()
    client = SessionClient(clock)
    engine, _ = _engine(client, clock)

    await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=1, turns=2),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=AppendActualOutputPolicy(),
        ),
    )

    second_messages = client.calls[1][3]
    assert second_messages[0] == ("user", "question-0-0")
    assert second_messages[1][0] == "assistant"
    assert second_messages[1][1].startswith("answer-")
    assert second_messages[2] == ("user", "question-0-1")


def test_append_actual_output_rejects_context_growth_past_frozen_bound() -> None:
    cursor = SessionCursor(session_count=1, turns=1)
    state = ContextState(session_id="session-0", unit_id="unit-0")

    with pytest.raises(MemoryError) as captured:
        AppendActualOutputPolicy(max_bytes=8).build(state, cursor.turns[("unit-0", 0)])

    message = str(captured.value)
    assert "session_id='session-0'" in message
    assert "unit_id='unit-0'" in message
    assert "observed_mb=" in message
    assert "configured_mb=0.000007629" in message
    assert "question-0-0" not in message
    assert state.messages == []
    assert state.bytes_used == 0


@pytest.mark.asyncio
async def test_fixed_sessions_stop_new_turns_at_duration_deadline() -> None:
    clock = FakeClock()
    client = SessionClient(clock)
    engine, events = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=2, turns=2),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=FixedThinkTime(seconds=1),
            context=RecordedContextPolicy(),
            duration_s=0.5,
        ),
    )

    assert [call[1] for call in client.calls] == ["unit-0-turn-0"]
    assert result.total == result.succeeded == 1
    assert result.sessions_started == 1
    assert result.sessions_failed == 1
    failures = [event.payload for event in events if isinstance(event.payload, SessionFailed)]
    assert failures[0].error_code == "duration_exhausted"


@pytest.mark.asyncio
async def test_failed_turn_ends_session_and_does_not_send_next_turn() -> None:
    clock = FakeClock()
    failed_turn = "unit-0-turn-0"
    client = SessionClient(clock, fail_turns={failed_turn})
    engine, events = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=1, turns=2),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=RecordedContextPolicy(),
        ),
    )

    assert result.total == result.failed == 1
    assert result.sessions_failed == 1
    assert len(client.calls) == 1
    assert len([e for e in events if isinstance(e.payload, SessionFailed)]) == 1


@pytest.mark.asyncio
async def test_retry_turn_is_bounded_and_reuses_identical_append_actual_input() -> None:
    clock = FakeClock()
    client = FailOnceSessionClient(clock)
    engine, events = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=1, turns=1),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=AppendActualOutputPolicy(),
            error_policy=SessionErrorPolicy(SessionErrorAction.RETRY_TURN, max_retries=1),
        ),
    )

    assert (result.total, result.failed, result.succeeded) == (1, 0, 1)
    assert result.sessions_completed == 1
    assert [call[1] for call in client.calls] == ["unit-0-turn-0", "unit-0-turn-0"]
    assert client.calls[0][3] == client.calls[1][3]
    assert client.specs[0].request_id == client.specs[1].request_id
    assert client.specs[0].attempt_id != client.specs[1].attempt_id
    lifecycle = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCompleted, RequestFailed, RequestRetried))
    ]
    assert [type(payload) for payload in lifecycle] == [
        RequestFailed,
        RequestRetried,
        RequestCompleted,
    ]
    assert lifecycle[0].logical_terminal is False
    assert lifecycle[2].logical_terminal is True


@pytest.mark.asyncio
async def test_exhausted_retry_has_one_terminal_logical_request_failure() -> None:
    clock = FakeClock()
    client = SessionClient(clock, fail_turns={"unit-0-turn-0"})
    engine, events = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=1, turns=1),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=RecordedContextPolicy(),
            error_policy=SessionErrorPolicy(SessionErrorAction.RETRY_TURN, max_retries=1),
        ),
    )

    lifecycle = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestFailed, RequestRetried))
    ]
    assert [type(payload) for payload in lifecycle] == [
        RequestFailed,
        RequestRetried,
        RequestFailed,
    ]
    assert [payload.logical_terminal for payload in lifecycle if isinstance(payload, RequestFailed)] == [
        False,
        True,
    ]
    assert client.specs[0].request_id == client.specs[1].request_id
    assert client.specs[0].attempt_id != client.specs[1].attempt_id
    assert (result.total, result.succeeded, result.failed) == (1, 0, 1)


@pytest.mark.asyncio
async def test_skip_turn_continues_session_after_failed_request() -> None:
    clock = FakeClock()
    client = SessionClient(clock, fail_turns={"unit-0-turn-0"})
    engine, _ = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=1, turns=2),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=RecordedContextPolicy(),
            error_policy=SessionErrorPolicy(SessionErrorAction.SKIP_TURN),
        ),
    )

    assert [call[1] for call in client.calls] == ["unit-0-turn-0", "unit-0-turn-1"]
    assert (result.total, result.failed, result.succeeded) == (2, 1, 1)
    assert result.sessions_completed == 1


@pytest.mark.asyncio
async def test_abort_trial_policy_fails_after_publishing_session_failure() -> None:
    clock = FakeClock()
    client = SessionClient(clock, fail_turns={"unit-0-turn-0"})
    engine, events = _engine(client, clock)

    with pytest.raises(RuntimeError, match="error policy aborted trial"):
        await engine.run(
            run_id="run",
            trial_id="trial",
            cursor=SessionCursor(session_count=1, turns=1),
            controller=FixedActiveSessionsController(
                active_sessions=1,
                max_in_flight=1,
                think_time=ZeroThinkTime(),
                context=RecordedContextPolicy(),
                error_policy=SessionErrorPolicy(SessionErrorAction.ABORT_TRIAL),
            ),
        )

    assert len([event for event in events if isinstance(event.payload, SessionFailed)]) == 1


@pytest.mark.asyncio
async def test_fixed_sessions_apply_skip_before_request_turn_limit() -> None:
    clock = FakeClock()
    client = SessionClient(clock)
    engine, _ = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=1, turns=4),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=RecordedContextPolicy(),
            skip_first_turn=True,
            max_request_turns=2,
        ),
    )

    assert [call[1] for call in client.calls] == [
        "unit-0-turn-1",
        "unit-0-turn-2",
    ]
    assert result.total == result.succeeded == 2
    assert result.sessions_started == result.sessions_completed == 1


@pytest.mark.asyncio
async def test_fixed_sessions_complete_fully_skipped_trace_without_fetching_turn() -> None:
    clock = FakeClock()
    client = SessionClient(clock)
    cursor = SessionCursor(session_count=1, turns=1)
    engine, _ = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=cursor,
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=RecordedContextPolicy(),
            skip_first_turn=True,
        ),
    )

    assert cursor.fetched_turns == []
    assert client.calls == []
    assert result.total == 0
    assert result.sessions_started == result.sessions_completed == 1


@pytest.mark.asyncio
async def test_fixed_sessions_resume_from_actual_first_turn_warmup_output() -> None:
    clock = FakeClock()
    client = SessionClient(clock)
    engine, _ = _engine(client, clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=SessionCursor(session_count=1, turns=2),
        controller=FixedActiveSessionsController(
            active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=AppendActualOutputPolicy(),
            first_turn_state=StaticFirstTurnState(),
        ),
    )

    assert result.total == result.succeeded == 1
    assert len(client.calls) == 1
    assert client.calls[0][1:] == (
        "unit-0-turn-1",
        0,
        (
            ("user", "question-0-0"),
            ("assistant", "warm-answer-unit-0"),
            ("user", "question-0-1"),
        ),
    )


def test_recorded_completion_gap_uses_request_completion_to_next_arrival() -> None:
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    current = Turn(
        turn_id="current",
        ordinal=0,
        request=RequestTemplate(
            source_request_id="current",
            input=ChatInput(messages=(Message("user", "current"),)),
            expected_input_tokens=1,
            max_output_tokens=1,
            historical_created_at=origin,
            historical_completed_at=origin + timedelta(seconds=2),
        ),
    )
    next_turn = Turn(
        turn_id="next",
        ordinal=1,
        request=RequestTemplate(
            source_request_id="next",
            input=ChatInput(messages=(Message("user", "next"),)),
            expected_input_tokens=1,
            max_output_tokens=1,
            historical_created_at=origin + timedelta(seconds=5),
        ),
    )

    delay = RecordedCompletionGapThinkTime().delay_ns(current, next_turn, SimpleNamespace())

    assert delay == 3_000_000_000


def test_arrival_gap_approximation_subtracts_actual_request_latency() -> None:
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    current = Turn(
        turn_id="current",
        ordinal=0,
        request=RequestTemplate(
            source_request_id="current",
            input=ChatInput(messages=(Message("user", "current"),)),
            expected_input_tokens=1,
            max_output_tokens=1,
            historical_created_at=origin,
        ),
    )
    next_turn = Turn(
        turn_id="next",
        ordinal=1,
        request=RequestTemplate(
            source_request_id="next",
            input=ChatInput(messages=(Message("user", "next"),)),
            expected_input_tokens=1,
            max_output_tokens=1,
            historical_created_at=origin + timedelta(seconds=5),
        ),
    )
    result = SimpleNamespace(
        started_offset_ns=10_000_000_000,
        completed_offset_ns=11_000_000_000,
    )

    assert ArrivalGapApproximationThinkTime().delay_ns(current, next_turn, result) == 4_000_000_000


def test_recorded_think_time_rejects_missing_timestamps() -> None:
    cursor = SessionCursor(session_count=1, turns=2)

    with pytest.raises(ValueError, match="historical completion"):
        RecordedCompletionGapThinkTime().delay_ns(
            cursor.fetch_turn("unit-0", 0),
            cursor.fetch_turn("unit-0", 1),
            SimpleNamespace(),
        )
