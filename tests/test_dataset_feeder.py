from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from perf_benchmark.core.models import (
    ChatInput,
    ConversationTraceRef,
    IndependentRequest,
    Message,
    RequestTemplate,
    Turn,
)
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline.cursor import WorkloadCursor
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline.sampling import SamplingConfig, SamplingService
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.admission import AlwaysAdmit
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.session import (
    RecordedContextPolicy,
    SessionErrorPolicy,
    ZeroThinkTime,
)
from perf_benchmark.engine.trial import (
    BoundedCursorAdapter,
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


class AsyncOnlyRequestCursor:
    def __init__(self) -> None:
        self.used = False

    async def fetch_units_async(self, _max_units: int, _max_bytes: int):
        if self.used:
            return []
        self.used = True
        return [
            IndependentRequest(
                unit_id="unit",
                request=RequestTemplate(
                    source_request_id="source",
                    input=ChatInput(messages=(Message("user", "hello"),)),
                    expected_input_tokens=1,
                    max_output_tokens=1,
                ),
                serialized_bytes=1,
            )
        ]

    def fetch_units(self, *_args):
        raise AssertionError("event loop used synchronous dataset fetch")

    def exhausted(self) -> bool:
        return self.used


class BoundedAsyncRequestCursor:
    def __init__(self, count: int) -> None:
        self.remaining = count
        self.requested_units: list[int] = []

    async def fetch_units_async(self, max_units: int, _max_bytes: int):
        self.requested_units.append(max_units)
        count = min(max_units, self.remaining)
        self.remaining -= count
        return [
            IndependentRequest(
                unit_id=f"unit-{self.remaining}-{index}",
                request=RequestTemplate(
                    source_request_id=f"source-{self.remaining}-{index}",
                    input=ChatInput(messages=(Message("user", "hello"),)),
                    expected_input_tokens=1,
                    max_output_tokens=1,
                ),
                serialized_bytes=1,
            )
            for index in range(count)
        ]

    def exhausted(self) -> bool:
        return self.remaining == 0


class AsyncOnlySessionCursor:
    def __init__(self) -> None:
        self.used = False
        self.unit = ConversationTraceRef(
            unit_id="conversation",
            session_key="session",
            user_key="user",
            turn_count=1,
            historical_started_at=datetime.now(timezone.utc),
            serialized_bytes=1,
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

    async def fetch_turn_async(self, unit_id: str, ordinal: int):
        assert (unit_id, ordinal) == ("conversation", 0)
        return self.turn

    def fetch_units(self, *_args):
        raise AssertionError("event loop used synchronous dataset fetch")

    def fetch_turn(self, *_args):
        raise AssertionError("event loop used synchronous turn fetch")

    def exhausted(self) -> bool:
        return self.used


def _engine() -> LoadEngine:
    ids = iter(f"id-{index}" for index in range(100))
    return LoadEngine(
        ImmediateClient(),
        EventPublisher(lambda _event: None, id_factory=lambda: next(ids)),
        id_factory=lambda: next(ids),
    )


def _independent_trial(cursor, *, concurrency: int = 1, max_units: int = 256) -> TrialInput:
    unused = NotApplicablePolicy("test")
    policy = ResolvedSchedulingPolicy(
        (PluginBinding("workload-controller", "fixed-concurrency", "1"),),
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
        BoundedCursorAdapter(cursor, max_units=max_units, max_bytes=1024 * 1024),
        policy,
        None,
        60_000_000_000,
        TrialLimits(concurrency, 0, max_units, 1024 * 1024, 0),
    )


def _session_trial(cursor) -> TrialInput:
    unused = NotApplicablePolicy("test")
    policy = ResolvedSchedulingPolicy(
        (PluginBinding("workload-controller", "fixed-active-sessions", "1"),),
        CapacityArrival(1),
        unused,
        ReadySelectionPolicy(ReadyDispatch.FIFO),
        ZeroThinkTime(),
        RecordedContextPolicy(),
        SessionErrorPolicy(),
        max_active_sessions=1,
        session_options=SessionExecutionOptions(),
    )
    return TrialInput(
        "run",
        "trial",
        BoundedCursorAdapter(cursor, max_units=1, max_bytes=1024 * 1024),
        policy,
        None,
        60_000_000_000,
        TrialLimits(1, 1, 1, 1024 * 1024, 1024 * 1024),
    )


@pytest.mark.asyncio
async def test_workload_cursor_fetch_runs_off_the_event_loop(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    source = write_jsonl("requests.jsonl", openai_rows)
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work"))
    selection = SamplingService(tmp_path / "selections").apply(
        prepared, SamplingConfig(), run_id="feeder"
    )
    cursor = WorkloadCursor(selection)
    event_loop_thread = threading.get_ident()
    worker_threads: list[int] = []
    original_fetch = cursor.fetch_units

    def slow_fetch(max_units: int, max_bytes: int):
        worker_threads.append(threading.get_ident())
        time.sleep(0.02)
        return original_fetch(max_units, max_bytes)

    cursor.fetch_units = slow_fetch
    progressed = asyncio.Event()

    async def heartbeat() -> None:
        await asyncio.sleep(0.001)
        progressed.set()

    try:
        units, _ = await asyncio.gather(cursor.fetch_units_async(2, 1024 * 1024), heartbeat())
    finally:
        cursor.close()

    assert len(units) == 2
    assert progressed.is_set()
    assert worker_threads and worker_threads[0] != event_loop_thread


@pytest.mark.asyncio
async def test_request_engine_uses_async_dataset_feeder() -> None:
    cursor = AsyncOnlyRequestCursor()
    result = await _engine().run_trial(_independent_trial(cursor))

    assert result.total == result.succeeded == 1


@pytest.mark.asyncio
async def test_feeder_requests_obey_prefetch_unit_limit() -> None:
    ids = iter(f"id-{index}" for index in range(100))
    cursor = BoundedAsyncRequestCursor(8)
    engine = LoadEngine(
        ImmediateClient(),
        EventPublisher(lambda _event: None, id_factory=lambda: next(ids)),
        id_factory=lambda: next(ids),
    )

    result = await engine.run_trial(_independent_trial(cursor, concurrency=8, max_units=3))

    assert result.total == 8
    assert sum(cursor.requested_units) >= 8
    assert max(cursor.requested_units) == 3


@pytest.mark.asyncio
async def test_session_engine_uses_async_unit_and_turn_feeder() -> None:
    cursor = AsyncOnlySessionCursor()
    result = await _engine().run_trial(_session_trial(cursor))

    assert result.total == result.succeeded == 1
    assert result.sessions_completed == 1


@pytest.mark.asyncio
async def test_engine_reports_client_event_loop_lag() -> None:
    ids = iter(f"id-{index}" for index in range(100))
    engine = LoadEngine(
        BlockingClient(),
        EventPublisher(lambda _event: None, id_factory=lambda: next(ids)),
        id_factory=lambda: next(ids),
        event_loop_probe_interval_s=0.001,
    )

    cursor = AsyncOnlyRequestCursor()
    result = await engine.run_trial(_independent_trial(cursor))

    assert result.max_event_loop_lag_ns >= 5_000_000
