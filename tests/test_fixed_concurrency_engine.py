from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from perf_benchmark.config import FixedConcurrencyConfig
from perf_benchmark.core.events import (
    FirstOutputReceived,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestScheduled,
    RequestStarted,
    RunPhase,
    TrialDrainTimedOut,
)
from perf_benchmark.core.models import ChatInput, IndependentRequest, Message, RequestTemplate
from perf_benchmark.core.runtime import DrainTimeoutError, RequestOutcome, RequestResult
from perf_benchmark.engine.arrival import RequestRateController
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.load_engine import LoadEngine


class MemoryCursor:
    def __init__(self, count: int) -> None:
        self.units = [
            IndependentRequest(
                unit_id=f"unit-{index}",
                request=RequestTemplate(
                    source_request_id=f"source-{index}",
                    input=ChatInput(messages=(Message("user", str(index)),)),
                    expected_input_tokens=1,
                    max_output_tokens=2,
                ),
            )
            for index in range(count)
        ]
        self.position = 0
        self.max_fetch_size = 0

    def fetch_units(self, max_units: int, max_bytes: int):
        self.max_fetch_size = max(self.max_fetch_size, max_units)
        result = self.units[self.position : self.position + max_units]
        self.position += len(result)
        return result

    def exhausted(self) -> bool:
        return self.position >= len(self.units)


class FakeClient:
    def __init__(self, *, fail_sources: set[str] | None = None) -> None:
        self.fail_sources = fail_sources or set()
        self.active = 0
        self.max_active = 0

    async def execute(self, spec, observer):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.005)
            outcome = (
                RequestOutcome.CLIENT_ERROR
                if spec.source_request_id in self.fail_sources
                else RequestOutcome.SUCCESS
            )
            return RequestResult(
                spec=spec,
                outcome=outcome,
                scheduled_offset_ns=1,
                started_offset_ns=2,
                first_output_offset_ns=3 if outcome is RequestOutcome.SUCCESS else None,
                completed_offset_ns=4,
                prompt_tokens=1,
                completion_tokens=2 if outcome is RequestOutcome.SUCCESS else 0,
                error_code=None if outcome is RequestOutcome.SUCCESS else "fake_error",
            )
        finally:
            self.active -= 1


class BlockingClient(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = 0

    async def execute(self, spec, observer):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.started.set()
        try:
            await self.release.wait()
            return RequestResult(
                spec=spec,
                outcome=RequestOutcome.SUCCESS,
                scheduled_offset_ns=1,
                started_offset_ns=2,
                first_output_offset_ns=3,
                completed_offset_ns=4,
            )
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.active -= 1


class FakeClock:
    def __init__(self) -> None:
        self.now = 0

    def monotonic_ns(self) -> int:
        return self.now


class StepClient:
    def __init__(self, clock: FakeClock, step_ns: int) -> None:
        self.clock = clock
        self.step_ns = step_ns

    async def execute(self, spec, observer):
        self.clock.now += self.step_ns
        await asyncio.sleep(0)
        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=self.clock.now,
            started_offset_ns=self.clock.now,
            first_output_offset_ns=self.clock.now,
            completed_offset_ns=self.clock.now,
        )


class ObservedOutputClient(FakeClient):
    async def execute(self, spec, observer):
        observer.on_first_output(3)
        observer.on_first_output(4)
        await asyncio.sleep(0)
        return await super().execute(spec, observer)


class CyclingMemoryCursor(MemoryCursor):
    def fetch_units(self, max_units: int, max_bytes: int):
        self.max_fetch_size = max(self.max_fetch_size, max_units)
        result = []
        for _ in range(max_units):
            result.append(self.units[self.position % len(self.units)])
            self.position += 1
        return result

    def exhausted(self) -> bool:
        return not self.units


def _engine(client, *, clock=None):
    events = []
    ids = iter(f"id-{index}" for index in range(10_000))
    publisher = EventPublisher(events.append, id_factory=lambda: next(ids))
    engine = LoadEngine(client, publisher, id_factory=lambda: next(ids), clock=clock)
    return engine, events


@pytest.mark.asyncio
async def test_fixed_concurrency_never_exceeds_limit() -> None:
    client = FakeClient()
    engine, events = _engine(client)
    cursor = MemoryCursor(11)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=cursor,
        controller=FixedConcurrencyController(concurrency=3),
    )

    assert result.total == 11
    assert result.succeeded == 11
    assert result.failed == 0
    assert client.max_active == 3
    assert result.max_in_flight == 3
    assert not hasattr(result, "results")
    assert cursor.max_fetch_size <= 3
    assert len([e for e in events if isinstance(e.payload, RequestCompleted)]) == 11
    assert [event.sequence for event in events] == list(range(len(events)))


@pytest.mark.asyncio
async def test_failures_release_slots_and_remaining_work_continues() -> None:
    client = FakeClient(fail_sources={"source-1", "source-4"})
    engine, events = _engine(client)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=MemoryCursor(7),
        controller=FixedConcurrencyController(concurrency=2),
    )

    assert (result.total, result.succeeded, result.failed) == (7, 5, 2)
    assert len([e for e in events if isinstance(e.payload, RequestFailed)]) == 2
    terminal_ids = [
        e.payload.request_id
        for e in events
        if isinstance(e.payload, (RequestCompleted, RequestFailed))
    ]
    assert len(terminal_ids) == len(set(terminal_ids)) == 7


@pytest.mark.asyncio
async def test_first_output_is_one_ordered_typed_fact_per_request() -> None:
    engine, events = _engine(ObservedOutputClient())

    await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=MemoryCursor(2),
        controller=FixedConcurrencyController(concurrency=2),
    )

    outputs = [event for event in events if isinstance(event.payload, FirstOutputReceived)]
    assert [(event.payload.request_id, event.payload.offset_ns) for event in outputs] == [
        (item.payload.request_id, 3) for item in events if isinstance(item.payload, RequestStarted)
    ]
    for output in outputs:
        request_events = [
            event.payload
            for event in events
            if getattr(event.payload, "request_id", None) == output.payload.request_id
        ]
        assert [type(item) for item in request_events] == [
            RequestScheduled,
            RequestStarted,
            FirstOutputReceived,
            RequestCompleted,
        ]


@pytest.mark.asyncio
async def test_first_output_critical_sink_failure_propagates() -> None:
    delivered = []

    def fail_output(event) -> None:
        delivered.append(event.payload)
        if isinstance(event.payload, FirstOutputReceived):
            raise RuntimeError("first-output sink failed")

    engine = LoadEngine(ObservedOutputClient(), EventPublisher(fail_output))

    with pytest.raises(RuntimeError, match="first-output sink failed"):
        await engine.run(
            run_id="run",
            trial_id="trial",
            cursor=MemoryCursor(1),
            controller=FixedConcurrencyController(concurrency=1),
        )
    assert any(isinstance(item, FirstOutputReceived) for item in delivered)
    assert not any(isinstance(item, RequestCompleted) for item in delivered)


@pytest.mark.asyncio
async def test_first_output_captures_phase_before_async_delivery() -> None:
    events = []
    publisher = EventPublisher(events.append, default_phase=RunPhase.WARMUP)

    class PhaseChangingClient(FakeClient):
        async def execute(self, spec, observer):
            observer.on_first_output(3)
            await publisher.change_phase("run", "trial", RunPhase.STEADY)
            return await super().execute(spec, observer)

    engine = LoadEngine(PhaseChangingClient(), publisher)
    await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=MemoryCursor(1),
        controller=FixedConcurrencyController(concurrency=1),
    )

    output = next(event for event in events if isinstance(event.payload, FirstOutputReceived))
    completed = next(event for event in events if isinstance(event.payload, RequestCompleted))
    assert output.phase is RunPhase.WARMUP
    assert completed.phase is RunPhase.STEADY


@pytest.mark.asyncio
async def test_blocked_requests_do_not_cause_eager_cursor_consumption() -> None:
    client = BlockingClient()
    engine, _events = _engine(client)
    cursor = MemoryCursor(1000)
    task = asyncio.create_task(
        engine.run(
            run_id="run",
            trial_id="trial",
            cursor=cursor,
            controller=FixedConcurrencyController(concurrency=2),
        )
    )

    await asyncio.wait_for(client.started.wait(), timeout=1)
    await asyncio.sleep(0)
    assert cursor.position == 2

    client.release.set()
    result = await asyncio.wait_for(task, timeout=5)
    assert result.total == 1000


@pytest.mark.asyncio
async def test_cancellation_cancels_in_flight_and_emits_one_terminal_event_each() -> None:
    client = BlockingClient()
    engine, events = _engine(client)
    task = asyncio.create_task(
        engine.run(
            run_id="run",
            trial_id="trial",
            cursor=MemoryCursor(20),
            controller=FixedConcurrencyController(concurrency=3),
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)
    await asyncio.sleep(0)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    cancelled = [e.payload for e in events if isinstance(e.payload, RequestCancelled)]
    started_ids = {e.payload.request_id for e in events if isinstance(e.payload, RequestStarted)}
    scheduled_ids = {
        e.payload.request_id for e in events if isinstance(e.payload, RequestScheduled)
    }
    assert client.cancelled == 3
    assert {event.request_id for event in cancelled} == started_ids == scheduled_ids
    assert len(cancelled) == 3


@pytest.mark.asyncio
async def test_drain_timeout_cancels_requests_and_emits_typed_fact() -> None:
    client = BlockingClient()
    engine, events = _engine(client)

    with pytest.raises(DrainTimeoutError, match="drain timed out"):
        await engine.run(
            run_id="run",
            trial_id="trial",
            cursor=MemoryCursor(1),
            controller=RequestRateController(1, 1, arrival="deterministic"),
            drain_timeout_s=0.001,
        )

    assert client.cancelled == 1
    assert len([event for event in events if isinstance(event.payload, RequestCancelled)]) == 1
    timeout = next(
        event.payload for event in events if isinstance(event.payload, TrialDrainTimedOut)
    )
    assert (timeout.in_flight, timeout.timeout_s) == (1, 0.001)


@pytest.mark.asyncio
async def test_critical_sink_failure_drains_in_flight_before_engine_exits() -> None:
    class DrainClient(FakeClient):
        def __init__(self) -> None:
            super().__init__()
            self.all_started = asyncio.Event()
            self.release = asyncio.Event()

        async def execute(self, spec, observer):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            if self.active == 3:
                self.all_started.set()
            try:
                await self.all_started.wait()
                if spec.source_request_id != "source-0":
                    await self.release.wait()
                return RequestResult(
                    spec=spec,
                    outcome=RequestOutcome.SUCCESS,
                    scheduled_offset_ns=1,
                    started_offset_ns=2,
                    first_output_offset_ns=3,
                    completed_offset_ns=4,
                )
            finally:
                self.active -= 1

    sink_failed = asyncio.Event()

    def fail_terminal(event) -> None:
        if isinstance(event.payload, RequestCompleted):
            sink_failed.set()
            raise RuntimeError("critical sink failed")

    client = DrainClient()
    engine = LoadEngine(client, EventPublisher(fail_terminal))
    task = asyncio.create_task(
        engine.run(
            run_id="run",
            trial_id="trial",
            cursor=MemoryCursor(3),
            controller=FixedConcurrencyController(concurrency=3),
        )
    )
    await asyncio.wait_for(client.all_started.wait(), timeout=1)
    await asyncio.wait_for(sink_failed.wait(), timeout=1)
    await asyncio.sleep(0)
    assert not task.done()

    client.release.set()
    with pytest.raises(RuntimeError, match="critical sink failed"):
        await asyncio.wait_for(task, timeout=1)
    assert client.active == 0


@pytest.mark.asyncio
async def test_fixed_concurrency_stops_admission_at_duration_and_drains() -> None:
    clock = FakeClock()
    client = StepClient(clock, step_ns=100_000_000)
    engine, _ = _engine(client, clock=clock)

    result = await engine.run(
        run_id="run",
        trial_id="trial",
        cursor=CyclingMemoryCursor(2),
        controller=FixedConcurrencyController(
            concurrency=1,
            duration_s=0.35,
        ),
    )

    assert result.total == result.succeeded == 4
    assert clock.now == 400_000_000


def test_cycle_requires_a_finite_duration() -> None:
    with pytest.raises(ValidationError, match="duration"):
        FixedConcurrencyConfig(
            concurrency=2,
            on_exhaustion="cycle",
        )
