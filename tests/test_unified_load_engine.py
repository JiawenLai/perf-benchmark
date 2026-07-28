from __future__ import annotations

import asyncio
from dataclasses import fields

import pytest

from perf_benchmark.core.events import RequestCompleted, RequestScheduled, RequestStarted
from perf_benchmark.core.models import ChatInput, IndependentRequest, Message, RequestTemplate
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.engine.admission import AlwaysAdmit
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.load_engine import LoadEngine, TrialSummary
from perf_benchmark.engine.trial import (
    BoundedCursorAdapter,
    CapacityArrival,
    NotApplicablePolicy,
    ResolvedSchedulingPolicy,
    TrialInput,
    TrialLimits,
)


class RecordingCursor:
    def __init__(self, count: int) -> None:
        self._units = [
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
        self._position = 0
        self.fetches: list[tuple[int, int]] = []

    async def fetch_units_async(self, max_units: int, max_bytes: int):
        self.fetches.append((max_units, max_bytes))
        result = self._units[self._position : self._position + max_units]
        self._position += len(result)
        return result

    def exhausted(self) -> bool:
        return self._position >= len(self._units)


class OrderedClock:
    def __init__(self) -> None:
        self.reads = 0

    def monotonic_ns(self) -> int:
        self.reads += 1
        return self.reads


class ReverseFirstPairClient:
    def __init__(self) -> None:
        self.records = []
        self.completion_order: list[str] = []
        self._waiting: list[tuple[object, asyncio.Future[RequestResult]]] = []

    async def execute(self, spec, observer):
        self.records.append(spec)
        if len(self.records) > 2:
            self.completion_order.append(spec.source_request_id)
            return _successful_result(spec)

        future = asyncio.get_running_loop().create_future()
        self._waiting.append((spec, future))
        if len(self._waiting) == 2:
            for waiting_spec, waiting_future in reversed(self._waiting):
                waiting_future.set_result(_successful_result(waiting_spec))
        result = await future
        self.completion_order.append(spec.source_request_id)
        return result


class RecordingPolicy:
    def __init__(self, delegate: ResolvedSchedulingPolicy) -> None:
        self._delegate = delegate
        self.snapshots = []

    @property
    def capacity_driven(self) -> bool:
        return self._delegate.capacity_driven

    def decide(self, snapshot):
        self.snapshots.append(snapshot)
        return self._delegate.decide(snapshot)


def _successful_result(spec) -> RequestResult:
    return RequestResult(
        spec=spec,
        outcome=RequestOutcome.SUCCESS,
        scheduled_offset_ns=1,
        started_offset_ns=2,
        first_output_offset_ns=3,
        completed_offset_ns=4,
        prompt_tokens=1,
        completion_tokens=2,
    )


def _fixed_concurrency_trial(cursor, policy, *, concurrency: int = 2) -> TrialInput:
    max_units, max_bytes = 3, 1234
    return TrialInput(
        run_id="run",
        trial_id="trial",
        cursor=BoundedCursorAdapter(cursor, max_units=max_units, max_bytes=max_bytes),
        policy=policy,
        duration_ns=None,
        drain_timeout_ns=1_000_000_000,
        limits=TrialLimits(
            max_in_flight=concurrency,
            max_active_sessions=0,
            max_buffered_units=max_units,
            max_buffered_bytes=max_bytes,
            max_context_bytes=0,
        ),
    )


def _recording_fixed_concurrency_policy(concurrency: int = 2) -> RecordingPolicy:
    unused = NotApplicablePolicy("test")
    resolved = ResolvedSchedulingPolicy(
        (PluginBinding("workload-controller", "fixed-concurrency", "1"),),
        CapacityArrival(concurrency),
        AlwaysAdmit(),
        unused,
        unused,
        unused,
        unused,
    )
    return RecordingPolicy(resolved)


@pytest.mark.asyncio
async def test_fixed_concurrency_runs_through_trial_seam_with_ordered_facts() -> None:
    cursor = RecordingCursor(3)
    policy = _recording_fixed_concurrency_policy()
    client = ReverseFirstPairClient()
    clock = OrderedClock()
    events = []
    request_ids = iter(f"request-id-{index}" for index in range(20))
    publisher = EventPublisher(
        events.append,
        id_factory=lambda: f"event-{len(events)}",
        monotonic_ns=lambda: 0,
    )
    engine = LoadEngine(client, publisher, id_factory=lambda: next(request_ids), clock=clock)

    summary = await engine.run_trial(_fixed_concurrency_trial(cursor, policy))

    assert summary == TrialSummary(
        total=3,
        succeeded=3,
        failed=0,
        attempts=3,
        admitted=3,
        rejected=0,
        expired=0,
        max_in_flight=2,
    )
    assert client.completion_order[:2] == ["source-1", "source-0"]
    assert [
        event.payload.result.spec.source_request_id
        for event in events
        if isinstance(event.payload, RequestCompleted)
    ] == ["source-0", "source-1", "source-2"]

    assert len({record.request_id for record in client.records}) == 3
    assert len({record.attempt_id for record in client.records}) == 3
    assert all(record.request_id != record.attempt_id for record in client.records)
    assert [
        event.payload.request_id
        for event in events
        if isinstance(event.payload, RequestScheduled)
    ] == [record.request_id for record in client.records]
    assert cursor.fetches == [(3, 1234)]

    request_events = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestScheduled, RequestStarted, RequestCompleted))
    ]
    assert [type(event) for event in request_events].count(RequestScheduled) == 3
    assert [type(event) for event in request_events].count(RequestStarted) == 3
    assert [type(event) for event in request_events].count(RequestCompleted) == 3
    snapshot_ticks = [snapshot.now_ns for snapshot in policy.snapshots]
    assert snapshot_ticks == sorted(set(snapshot_ticks))
    assert clock.reads >= len(snapshot_ticks)
    assert all(
        {field.name for field in fields(snapshot)}.isdisjoint(
            {"prompt", "response", "cursor", "task", "payload"}
        )
        for snapshot in policy.snapshots
    )
