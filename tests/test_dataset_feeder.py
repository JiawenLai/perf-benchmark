from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

import pytest

from perf_benchmark.core.events import RequestCompleted, RequestScheduled, RequestStarted
from perf_benchmark.core.models import (
    ChatInput,
    ExecutionSequence,
    Message,
    RequestTemplate,
    Turn,
    WorkloadView,
)
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.plugins.host.catalog import PluginActivation
from perf_benchmark.engine.support.events import EventPublisher
from perf_benchmark.engine.policies.admission import AlwaysAdmit
from perf_benchmark.engine.kernel.load_engine import LoadEngine
from perf_benchmark.engine.policies.session import (
    RecordedContextPolicy,
    SessionErrorPolicy,
    ZeroThinkTime,
)
from perf_benchmark.engine.kernel.trial import (
    CapacityArrival,
    NotApplicablePolicy,
    ReadySelectionPolicy,
    ResolvedSchedulingPolicy,
    SessionExecutionOptions,
    TrialInput,
    TrialLimits,
)
from perf_benchmark.core.models import ReadyDispatch


class ImmediateClient:
    async def execute(self, spec, _observer):
        await asyncio.sleep(0)
        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=0,
            started_offset_ns=0,
            first_output_offset_ns=1,
            completed_offset_ns=2,
            completion_tokens=1,
        )


class BlockingClient(ImmediateClient):
    async def execute(self, spec, observer):
        time.sleep(0.02)
        return await super().execute(spec, observer)


class AsyncOnlyRequestFeed:
    def __init__(self) -> None:
        self.used = False

    async def fetch_units_async(self, _max_units: int, _max_bytes: int):
        if self.used:
            return []
        self.used = True
        return [
            ExecutionSequence(
                sequence_id="unit",
                workload_view=WorkloadView.REQUEST,
                request_projection_id="unit",
                turns=(
                    Turn(
                        "unit",
                        0,
                        RequestTemplate(
                            source_request_id="source",
                            input=ChatInput(messages=(Message("user", "hello"),)),
                            expected_input_tokens=1,
                            max_output_tokens=1,
                        ),
                    ),
                ),
                serialized_bytes=1,
            )
        ]

    def fetch_units(self, *_args):
        raise AssertionError("event loop used synchronous dataset fetch")

    def exhausted(self) -> bool:
        return self.used


class BoundedAsyncRequestFeed:
    def __init__(self, count: int) -> None:
        self.remaining = count
        self.requested_units: list[int] = []

    async def fetch_units_async(self, max_units: int, _max_bytes: int):
        self.requested_units.append(max_units)
        count = min(max_units, self.remaining)
        self.remaining -= count
        return [
            ExecutionSequence(
                sequence_id=f"unit-{self.remaining}-{index}",
                workload_view=WorkloadView.REQUEST,
                request_projection_id=f"unit-{self.remaining}-{index}",
                turns=(
                    Turn(
                        f"unit-{self.remaining}-{index}",
                        0,
                        RequestTemplate(
                            source_request_id=f"source-{self.remaining}-{index}",
                            input=ChatInput(messages=(Message("user", "hello"),)),
                            expected_input_tokens=1,
                            max_output_tokens=1,
                        ),
                    ),
                ),
                serialized_bytes=1,
            )
            for index in range(count)
        ]

    def exhausted(self) -> bool:
        return self.remaining == 0


class AsyncOnlySessionFeed:
    def __init__(self) -> None:
        self.used = False
        self.unit = ExecutionSequence(
            sequence_id="conversation",
            workload_view=WorkloadView.SESSION,
            session_key="conversation",
            user_key="user",
            turn_count=1,
            historical_started_at=datetime.now(timezone.utc),
            serialized_bytes=1,
            turn_offset=0,
        )
        self.turn = Turn(
            turn_id="turn",
            ordinal=0,
            request=RequestTemplate(
                source_request_id="source",
                input=ChatInput(messages=(Message("user", "hello"),)),
                expected_input_tokens=1,
                max_output_tokens=1,
            ),
        )

    async def fetch_units_async(self, _max_units: int, _max_bytes: int):
        if self.used:
            return []
        self.used = True
        return [self.unit]

    async def fetch_turn_async(self, turn_offset: int, ordinal: int):
        assert (turn_offset, ordinal) == (0, 0)
        return self.turn

    def fetch_units(self, *_args):
        raise AssertionError("event loop used synchronous dataset fetch")

    def fetch_turn(self, *_args):
        raise AssertionError("event loop used synchronous turn fetch")

    def exhausted(self) -> bool:
        return self.used


class MultiTurnSessionFeed(AsyncOnlySessionFeed):
    def __init__(self) -> None:
        super().__init__()
        self.unit = ExecutionSequence(
            sequence_id="conversation",
            workload_view=WorkloadView.SESSION,
            session_key="conversation",
            user_key="user",
            turn_count=2,
            historical_started_at=datetime.now(timezone.utc),
            serialized_bytes=2,
            turn_offset=0,
        )
        self.turns = tuple(
            Turn(
                turn_id=f"turn-{ordinal}",
                ordinal=ordinal,
                request=RequestTemplate(
                    source_request_id=f"source-{ordinal}",
                    input=ChatInput(messages=(Message("user", f"hello-{ordinal}"),)),
                    expected_input_tokens=1,
                    max_output_tokens=1,
                ),
            )
            for ordinal in range(2)
        )

    async def fetch_turn_async(self, turn_offset: int, ordinal: int):
        assert turn_offset == 0
        return self.turns[ordinal]


def _engine() -> LoadEngine:
    ids = iter(f"id-{index}" for index in range(100))
    return LoadEngine(
        ImmediateClient(),
        EventPublisher(lambda _event: None, id_factory=lambda: next(ids)),
        id_factory=lambda: next(ids),
    )


def _independent_trial(feed, *, concurrency: int = 1, max_units: int = 256) -> TrialInput:
    unused = NotApplicablePolicy("test")
    policy = ResolvedSchedulingPolicy(
        (
            PluginActivation(
                name="fixed-concurrency",
                plugin="fixed-concurrency",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("workload-controller",),
            ),
        ),
        CapacityArrival(concurrency),
        AlwaysAdmit(),
        unused,
        unused,
        unused,
        unused,
    )
    return TrialInput(
        "run",
        "trial",
        feed,
        policy,
        None,
        60_000_000_000,
        TrialLimits(concurrency, 0, max_units, 1024 * 1024, 0),
    )


def _session_trial(feed) -> TrialInput:
    unused = NotApplicablePolicy("test")
    policy = ResolvedSchedulingPolicy(
        (
            PluginActivation(
                name="fixed-active-sessions",
                plugin="fixed-active-sessions",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("workload-controller",),
            ),
        ),
        CapacityArrival(1),
        unused,
        ReadySelectionPolicy(ReadyDispatch.ROUND_ROBIN),
        ZeroThinkTime(),
        RecordedContextPolicy(),
        SessionErrorPolicy(),
        max_active_sessions=1,
        session_options=SessionExecutionOptions(),
    )
    return TrialInput(
        "run",
        "trial",
        feed,
        policy,
        None,
        60_000_000_000,
        TrialLimits(1, 1, 1, 1024 * 1024, 1024 * 1024),
    )


@pytest.mark.asyncio
async def test_request_engine_uses_async_dataset_feeder() -> None:
    feed = AsyncOnlyRequestFeed()
    result = await _engine().run_trial(_independent_trial(feed))

    assert result.total == result.succeeded == 1


@pytest.mark.asyncio
async def test_feeder_requests_obey_prefetch_unit_limit() -> None:
    ids = iter(f"id-{index}" for index in range(100))
    feed = BoundedAsyncRequestFeed(8)
    engine = LoadEngine(
        ImmediateClient(),
        EventPublisher(lambda _event: None, id_factory=lambda: next(ids)),
        id_factory=lambda: next(ids),
    )

    result = await engine.run_trial(_independent_trial(feed, concurrency=8, max_units=3))

    assert result.total == 8
    assert sum(feed.requested_units) >= 8
    assert max(feed.requested_units) == 3


@pytest.mark.asyncio
async def test_session_engine_uses_async_unit_and_turn_feeder() -> None:
    feed = AsyncOnlySessionFeed()
    result = await _engine().run_trial(_session_trial(feed))

    assert result.total == result.succeeded == 1
    assert result.sessions_completed == 1


@pytest.mark.asyncio
async def test_one_and_multi_turn_sequences_share_logical_request_attempt_lifecycle() -> None:
    async def run(feed, trial_factory):
        events = []
        ids = iter(f"id-{index}" for index in range(100))
        engine = LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, id_factory=lambda: next(ids)),
            id_factory=lambda: next(ids),
        )
        summary = await engine.run_trial(trial_factory(feed))
        lifecycle = [
            event.payload
            for event in events
            if isinstance(
                event.payload,
                (RequestScheduled, RequestStarted, RequestCompleted),
            )
        ]
        return summary, lifecycle

    request_summary, request_lifecycle = await run(AsyncOnlyRequestFeed(), _independent_trial)
    session_summary, session_lifecycle = await run(MultiTurnSessionFeed(), _session_trial)

    assert request_summary.total == request_summary.succeeded == 1
    assert session_summary.total == session_summary.succeeded == 2
    assert [type(item) for item in request_lifecycle] == [
        RequestScheduled,
        RequestStarted,
        RequestCompleted,
    ]
    assert [type(item) for item in session_lifecycle] == [
        RequestScheduled,
        RequestStarted,
        RequestCompleted,
    ] * 2
    completions = [
        item
        for item in (*request_lifecycle, *session_lifecycle)
        if isinstance(item, RequestCompleted)
    ]
    assert len({item.request_id for item in completions}) == 3
    assert all(item.result.spec.attempt_id for item in completions)


@pytest.mark.asyncio
async def test_engine_reports_client_event_loop_lag() -> None:
    ids = iter(f"id-{index}" for index in range(100))
    engine = LoadEngine(
        BlockingClient(),
        EventPublisher(lambda _event: None, id_factory=lambda: next(ids)),
        id_factory=lambda: next(ids),
        event_loop_probe_interval_s=0.001,
    )

    feed = AsyncOnlyRequestFeed()
    result = await engine.run_trial(_independent_trial(feed))

    assert result.max_event_loop_lag_ns >= 5_000_000
