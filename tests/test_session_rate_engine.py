from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from perf_benchmark.core.events import ClientLagSampled, PermitCreated, PermitUnmet, QueueSampled
from perf_benchmark.config import (
    FixedSessionArrivalRateAdmissionConfig,
    HistoricalSessionArrivalAdmissionConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import (
    ChatInput,
    ConversationTraceRef,
    Message,
    RequestTemplate,
    Turn,
)
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    FixedSessionArrivalRateAdmission,
    FixedThinkTime,
    HistoricalSessionArrivalAdmission,
    ReadySessionQueue,
    SessionAdmissionAction,
    RecordedContextPolicy,
    SessionRequestRateController,
    WeightedReadyVsNewAdmission,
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


class ConversationCursor:
    def __init__(self, session_count: int, turns: int) -> None:
        self.units = [
            ConversationTraceRef(
                unit_id=f"unit-{session}",
                session_key=f"trace-{session}",
                user_key=f"user-{session}",
                turn_count=turns,
                historical_started_at=datetime.fromtimestamp(session, tz=timezone.utc),
            )
            for session in range(session_count)
        ]
        self.position = 0
        self.fetched_turns: list[tuple[str, int]] = []

    def fetch_units(self, max_units: int, max_bytes: int):
        units = self.units[self.position : self.position + max_units]
        self.position += len(units)
        return units

    def fetch_turn(self, unit_id: str, ordinal: int) -> Turn:
        self.fetched_turns.append((unit_id, ordinal))
        return Turn(
            turn_id=f"{unit_id}-turn-{ordinal}",
            ordinal=ordinal,
            request=RequestTemplate(
                source_request_id=f"{unit_id}-request-{ordinal}",
                input=ChatInput(messages=(Message("user", f"{unit_id}/{ordinal}"),)),
                expected_input_tokens=1,
                max_output_tokens=1,
            ),
        )

    def exhausted(self) -> bool:
        return self.position == len(self.units)


class SerialTrackingClient:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.calls: list[tuple[str, str, int]] = []
        self.inputs: list[tuple[tuple[str, str], ...]] = []
        self.in_flight_sessions: set[str] = set()
        self.concurrent_turn_violations = 0

    async def execute(self, spec, observer):
        if spec.session_id in self.in_flight_sessions:
            self.concurrent_turn_violations += 1
        self.in_flight_sessions.add(spec.session_id)
        now = self.clock.monotonic_ns()
        self.calls.append((spec.session_id, spec.turn_id, now))
        self.inputs.append(tuple((item.role, item.content) for item in spec.input.messages))
        await asyncio.sleep(0)
        self.in_flight_sessions.remove(spec.session_id)
        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=now,
            started_offset_ns=now,
            first_output_offset_ns=now,
            completed_offset_ns=now,
            completion_tokens=1,
        )


def _controller(
    *,
    think_time,
    rate: float = 2,
    admission=None,
    skip_first_turn: bool = False,
    max_request_turns: int | None = None,
) -> SessionRequestRateController:
    return SessionRequestRateController(
        request_rate=rate,
        arrival="deterministic",
        max_active_sessions=2,
        max_in_flight=2,
        think_time=think_time,
        context=RecordedContextPolicy(),
        admission=admission
        or WeightedReadyVsNewAdmission(ready_weight=1, new_session_weight=1, seed=7),
        skip_first_turn=skip_first_turn,
        max_request_turns=max_request_turns,
    )


def _engine(client, clock, events=None):
    ids = iter(f"id-{index}" for index in range(10_000))
    return LoadEngine(
        client,
        EventPublisher(
            events.append if events is not None else lambda _event: None,
            id_factory=lambda: next(ids),
        ),
        id_factory=lambda: next(ids),
        clock=clock,
    )


@pytest.mark.asyncio
async def test_session_request_rate_has_one_global_permit_stream() -> None:
    clock = FakeClock()
    client = SerialTrackingClient(clock)

    result = await _engine(client, clock).run(
        run_id="run",
        trial_id="trial",
        cursor=ConversationCursor(session_count=2, turns=2),
        controller=_controller(think_time=ZeroThinkTime()),
    )

    assert [call[2] for call in client.calls] == [
        0,
        500_000_000,
        1_000_000_000,
        1_500_000_000,
    ]
    assert result.total == result.succeeded == 4
    assert result.sessions_started == result.sessions_completed == 2
    assert result.max_active_sessions <= 2
    assert client.concurrent_turn_violations == 0


@pytest.mark.asyncio
async def test_session_id_named_new_does_not_collide_with_admission_action() -> None:
    clock = FakeClock()
    client = SerialTrackingClient(clock)
    ids = iter(("new", "request-1", "attempt-1", "request-2", "attempt-2"))
    engine = LoadEngine(
        client,
        EventPublisher(lambda _event: None, id_factory=lambda: "event"),
        id_factory=lambda: next(ids),
        clock=clock,
    )

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=ConversationCursor(session_count=1, turns=2),
        controller=_controller(think_time=ZeroThinkTime(), rate=2),
    )

    assert [call[0] for call in client.calls] == ["new", "new"]
    assert result.total == result.succeeded == 2


@pytest.mark.asyncio
async def test_permits_expire_while_all_sessions_are_thinking() -> None:
    clock = FakeClock()
    client = SerialTrackingClient(clock)
    controller = _controller(think_time=FixedThinkTime(0.25), rate=10)
    events = []

    result = await _engine(client, clock, events).run(
        run_id="run",
        trial_id="trial",
        cursor=ConversationCursor(session_count=1, turns=2),
        controller=controller,
    )

    assert [call[2] for call in client.calls] == [0, 400_000_000]
    assert result.unmet_permits == 3
    assert controller.unmet_permits == 3
    assert len([event for event in events if isinstance(event.payload, PermitCreated)]) == 5
    unmet = [event.payload for event in events if isinstance(event.payload, PermitUnmet)]
    assert [item.due_offset_ns for item in unmet] == [100_000_000, 200_000_000, 300_000_000]
    lag = [event.payload for event in events if isinstance(event.payload, ClientLagSampled)]
    assert lag == [ClientLagSampled(0, 0), ClientLagSampled(400_000_000, 0)]
    queue = [event.payload for event in events if isinstance(event.payload, QueueSampled)]
    assert queue == [
        QueueSampled(0, 0, 0, 0),
        QueueSampled(0, 0, 1, 0),
        QueueSampled(0, 0, 1, 0),
        QueueSampled(0, 0, 1, 0),
        QueueSampled(0, 1, 1, 0),
    ]


@pytest.mark.asyncio
async def test_session_rate_applies_skip_before_request_turn_limit() -> None:
    clock = FakeClock()
    client = SerialTrackingClient(clock)

    result = await _engine(client, clock).run(
        run_id="run",
        trial_id="trial",
        cursor=ConversationCursor(session_count=1, turns=4),
        controller=_controller(
            think_time=ZeroThinkTime(),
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
async def test_session_rate_consumes_fully_skipped_trace_without_fetching_turn() -> None:
    clock = FakeClock()
    client = SerialTrackingClient(clock)
    cursor = ConversationCursor(session_count=1, turns=1)

    result = await _engine(client, clock).run(
        run_id="run",
        trial_id="trial",
        cursor=cursor,
        controller=_controller(
            think_time=ZeroThinkTime(),
            skip_first_turn=True,
        ),
    )

    assert cursor.fetched_turns == []
    assert client.calls == []
    assert result.total == 0
    assert result.sessions_started == result.sessions_completed == 1


@pytest.mark.asyncio
async def test_session_rate_resumes_from_actual_first_turn_warmup_output() -> None:
    class FirstTurnState:
        def load(self, unit_id: str) -> str:
            return f"warm-answer-{unit_id}"

    clock = FakeClock()
    client = SerialTrackingClient(clock)
    controller = _controller(think_time=ZeroThinkTime())
    controller.context = AppendActualOutputPolicy()
    controller.first_turn_state = FirstTurnState()

    result = await _engine(client, clock).run(
        run_id="run",
        trial_id="trial",
        cursor=ConversationCursor(session_count=1, turns=2),
        controller=controller,
    )

    assert result.total == result.succeeded == 1
    assert [call[1] for call in client.calls] == ["unit-0-turn-1"]
    assert client.inputs == [
        (
            ("user", "unit-0/0"),
            ("assistant", "warm-answer-unit-0"),
            ("user", "unit-0/1"),
        )
    ]


def test_session_admission_policy_is_explicit_and_seeded() -> None:
    first = WeightedReadyVsNewAdmission(ready_weight=1, new_session_weight=3, seed=99)
    second = WeightedReadyVsNewAdmission(ready_weight=1, new_session_weight=3, seed=99)

    assert [first.choose(has_ready=True, can_admit=True) for _ in range(20)] == [
        second.choose(has_ready=True, can_admit=True) for _ in range(20)
    ]
    with pytest.raises(TypeError):
        SessionRequestRateController(
            request_rate=1,
            arrival="deterministic",
            max_active_sessions=1,
            max_in_flight=1,
            think_time=ZeroThinkTime(),
            context=RecordedContextPolicy(),
        )


@pytest.mark.asyncio
async def test_fixed_session_arrival_rate_competes_with_ready_turns() -> None:
    clock = FakeClock()
    client = SerialTrackingClient(clock)
    controller = _controller(
        think_time=ZeroThinkTime(),
        rate=4,
        admission=FixedSessionArrivalRateAdmission(
            session_rate=1,
            arrival="deterministic",
        ),
    )

    result = await _engine(client, clock).run(
        run_id="run",
        trial_id="trial",
        cursor=ConversationCursor(session_count=2, turns=2),
        controller=controller,
    )

    assert [call[2] for call in client.calls] == [
        0,
        250_000_000,
        1_000_000_000,
        1_250_000_000,
    ]
    assert result.unmet_permits == controller.unmet_permits == 2
    assert result.sessions_started == result.sessions_completed == 2


def test_historical_session_arrival_replays_trace_start_times() -> None:
    policy = HistoricalSessionArrivalAdmission(time_scale=2)
    first, second = ConversationCursor(session_count=5, turns=1).units[0::4]

    assert (
        policy.choose(
            now_offset_ns=0,
            has_ready=True,
            can_admit=True,
            pending_session=first,
        )
        is SessionAdmissionAction.NEW
    )
    assert (
        policy.choose(
            now_offset_ns=1_999_999_999,
            has_ready=True,
            can_admit=True,
            pending_session=second,
        )
        is SessionAdmissionAction.READY
    )
    assert (
        policy.choose(
            now_offset_ns=2_000_000_000,
            has_ready=True,
            can_admit=True,
            pending_session=second,
        )
        is SessionAdmissionAction.NEW
    )


@pytest.mark.parametrize(
    ("admission", "expected_type"),
    [
        (
            {
                "kind": "fixed-session-arrival-rate",
                "session_rate": 2,
                "arrival": "deterministic",
            },
            FixedSessionArrivalRateAdmissionConfig,
        ),
        (
            {"kind": "historical-session-arrival", "time_scale": 4},
            HistoricalSessionArrivalAdmissionConfig,
        ),
    ],
)
def test_session_admission_variants_are_typed(admission, expected_type) -> None:
    config = SessionRequestRateConfig.model_validate(
        {
            "request_rate": 10,
            "max_active_sessions": 4,
            "max_in_flight_requests": 4,
            "think_time": {"kind": "zero"},
            "session_admission": admission,
        }
    )

    assert isinstance(config.session_admission, expected_type)


def test_round_robin_ready_dispatch_follows_active_session_order() -> None:
    queue = ReadySessionQueue(mode="round-robin", seed=1)
    for session_id in ("a", "b", "c"):
        queue.register(session_id)
        queue.add(session_id)

    assert queue.pop() == "a"
    queue.add("a")
    assert queue.pop() == "b"
    queue.add("b")
    assert queue.pop() == "c"


def test_round_robin_continues_after_last_dispatched_session_exits() -> None:
    queue = ReadySessionQueue(mode="round-robin", seed=1)
    for session_id in ("a", "b", "c"):
        queue.register(session_id)
        queue.add(session_id)

    assert queue.pop() == "a"
    queue.add("a")
    assert queue.pop() == "b"
    queue.remove("b")

    assert queue.pop() == "c"


def test_fifo_ready_dispatch_follows_readiness_order() -> None:
    queue = ReadySessionQueue(mode="fifo", seed=1)
    for session_id in ("a", "b", "c"):
        queue.register(session_id)
    for session_id in ("c", "a", "b"):
        queue.add(session_id)

    assert [queue.pop(), queue.pop(), queue.pop()] == ["c", "a", "b"]


def test_random_ready_dispatch_is_seeded_and_active_bounded() -> None:
    def selections() -> list[str]:
        queue = ReadySessionQueue(mode="random", seed=99)
        for session_id in ("a", "b", "c", "d"):
            queue.register(session_id)
            queue.add(session_id)
        return [queue.pop() for _ in range(4)]

    assert selections() == selections()

    queue = ReadySessionQueue(mode="fifo", seed=1)
    queue.register("removed")
    queue.add("removed")
    queue.remove("removed")
    assert not queue


@pytest.mark.parametrize("mode", ["fifo", "round-robin", "random"])
def test_ready_dispatch_mode_is_part_of_effective_config(mode: str) -> None:
    config = SessionRequestRateConfig.model_validate(
        {
            "request_rate": 10,
            "max_active_sessions": 4,
            "max_in_flight_requests": 4,
            "think_time": {"kind": "zero"},
            "session_admission": {
                "kind": "weighted-ready-vs-new",
                "ready_weight": 1,
                "new_session_weight": 1,
            },
            "ready_dispatch": mode,
        }
    )

    assert config.ready_dispatch == mode
