from __future__ import annotations

import asyncio
import gc
import sqlite3
import threading
import time
import tracemalloc
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from itertools import cycle
from pathlib import Path

import pytest

import perf_benchmark.datasets.pipeline.feed as feed_module

from perf_benchmark.core.models import (
    ChatInput,
    ConversationTraceRef,
    IndependentRequest,
    Message,
    RequestTemplate,
    FeedPlan,
    Turn,
)
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed, WorkloadFeed
from perf_benchmark.application.selection_assembly import (
    configured_selection_assembly as SelectionAssemblyService,
)
from perf_benchmark.config import SelectionConfigModel


class InMemoryWorkloadFeed(WorkloadFeed):
    def __init__(self, units, plan, *, turns=None) -> None:
        super().__init__(plan)
        selected = units[plan.rank_start : None if plan.rank_count is None else plan.rank_start + plan.rank_count]
        self._iterator = iter(cycle(selected) if plan.cycle else selected)
        self._turns, self._done = turns or {}, not selected

    def _next_unit(self):
        unit = next(self._iterator, None)
        self._done = unit is None
        return unit

    def _fetch_turn(self, unit_id, ordinal):
        return self._turns[(unit_id, ordinal)]


def _request(index: int, *, serialized_bytes: int = 32) -> IndependentRequest:
    return IndependentRequest(
        unit_id=f"request-{index:02d}",
        request=RequestTemplate(
            source_request_id=f"source-{index:02d}",
            input=ChatInput(messages=(Message("user", str(index)),)),
            expected_input_tokens=1,
            max_output_tokens=1,
        ),
        serialized_bytes=serialized_bytes,
    )


class _ConnectionProxy:
    def __init__(self, connection, closed) -> None:
        self._connection, self._closed = connection, closed

    @property
    def row_factory(self):
        return self._connection.row_factory

    @row_factory.setter
    def row_factory(self, value) -> None:
        self._connection.row_factory = value

    def execute(self, *args, **kwargs):
        return self._connection.execute(*args, **kwargs)

    def close(self) -> None:
        self._closed()
        self._connection.close()


class _ReadOnlyPreparedProxy:
    def __init__(self, connection, write_errors: list[sqlite3.OperationalError]) -> None:
        self._connection, self._write_errors = connection, write_errors

    @property
    def row_factory(self):
        return self._connection.row_factory

    @row_factory.setter
    def row_factory(self, value) -> None:
        self._connection.row_factory = value

    def execute(self, statement, parameters=()):
        result = self._connection.execute(statement, parameters)
        if statement.lstrip().startswith("ATTACH DATABASE"):
            try:
                self._connection.execute("DELETE FROM prepared.workload_units")
            except sqlite3.OperationalError as error:
                self._write_errors.append(error)
        return result

    def close(self) -> None:
        self._connection.close()


def _selection(tmp_path: Path, write_jsonl, count: int):
    source = write_jsonl(
        f"feed-{count}.jsonl",
        (
            {
                "id": f"request-{index:02d}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(count)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / f"work-{count}"))
    return SelectionAssemblyService(
        tmp_path / f"selections-{count}", SelectionConfigModel()
    ).apply(
        prepared,
        run_id=f"feed-run-{count}",
    )


def _session_facts():
    units, turns = [], {}
    for session in ("a", "b"):
        units.append(
            ConversationTraceRef(
                unit_id=f"conversation-{session}",
                session_key=session,
                user_key=f"user-{session}",
                turn_count=2,
                historical_started_at=datetime.fromtimestamp(10, tz=timezone.utc),
                serialized_bytes=32,
            )
        )
        for ordinal in range(2):
            request_id = f"{session}-{ordinal}"
            turns[(f"conversation-{session}", ordinal)] = Turn(
                turn_id=request_id,
                ordinal=ordinal,
                request=RequestTemplate(
                    source_request_id=request_id,
                    input=ChatInput(messages=(Message("user", f"question-{request_id}"),)),
                    expected_input_tokens=None,
                    max_output_tokens=None,
                    historical_created_at=datetime.fromtimestamp(10 + ordinal, tz=timezone.utc),
                ),
            )
    return tuple(units), turns


def _session_selection(tmp_path: Path, write_jsonl):
    source = write_jsonl(
        "feed-sessions.jsonl",
        (
            {
                "id": f"{session}-{ordinal}",
                "conversation_id": session,
                "token_name": f"user-{session}",
                "created": 10 + ordinal,
                "messages": [
                    {"role": "user", "content": f"question-{session}-{ordinal}"}
                ],
            }
            for session in ("a", "b")
            for ordinal in range(2)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), ConversationTraceBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "session-work"))
    return SelectionAssemblyService(
        tmp_path / "session-selections", SelectionConfigModel()
    ).apply(
        prepared,
        run_id="session-feed-run",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter", ["memory", "sqlite"])
async def test_feed_replays_session_window_and_fetches_ordered_turn_facts(
    adapter: str, tmp_path: Path, write_jsonl
) -> None:
    units, turns = _session_facts()
    plan = FeedPlan(rank_start=1, rank_count=1, cycle=True, max_units=2, max_bytes=4096)
    feed = (
        InMemoryWorkloadFeed(units, plan, turns=turns)
        if adapter == "memory"
        else SqliteWorkloadFeed(_session_selection(tmp_path, write_jsonl), plan)
    )

    try:
        sessions = await feed.fetch_units_async()
        first = await feed.fetch_turn_async(sessions[0].unit_id, 0)
        second = await feed.fetch_turn_async(sessions[0].unit_id, 1)
    finally:
        await feed.close()

    assert [session.session_key for session in sessions] == ["b", "b"]
    assert sessions[0].unit_id == sessions[1].unit_id
    assert sessions[0].historical_started_at == datetime.fromtimestamp(10, tz=timezone.utc)
    assert [(turn.turn_id, turn.ordinal) for turn in (first, second)] == [("b-0", 0), ("b-1", 1)]
    assert [turn.request.historical_created_at for turn in (first, second)] == [
        datetime.fromtimestamp(10, tz=timezone.utc),
        datetime.fromtimestamp(11, tz=timezone.utc),
    ]
    assert [turn.request.input.messages[-1].content for turn in (first, second)] == [
        "question-b-0",
        "question-b-1",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter", ["memory", "sqlite"])
async def test_feed_replays_one_frozen_rank_window_through_both_adapters(
    adapter: str, tmp_path: Path, write_jsonl
) -> None:
    plan = FeedPlan(rank_start=1, rank_count=2, cycle=True, max_units=3, max_bytes=4096)
    factories: dict[str, Callable[[], WorkloadFeed]] = {
        "memory": lambda: InMemoryWorkloadFeed(tuple(_request(index) for index in range(4)), plan),
        "sqlite": lambda: SqliteWorkloadFeed(_selection(tmp_path, write_jsonl, 4), plan),
    }
    feed = factories[adapter]()

    try:
        units = await feed.fetch_units_async(99, 99_999)
        exhausted = feed.exhausted()
    finally:
        await feed.close()

    assert [unit.unit_id for unit in units] == ["request-01", "request-02", "request-01"]
    assert exhausted is False
    with pytest.raises(RuntimeError, match="closed"):
        await feed.fetch_units_async(1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter", ["memory", "sqlite"])
async def test_feed_exhaustion_matches_after_exact_and_empty_windows(
    adapter: str, tmp_path: Path, write_jsonl
) -> None:
    selection = _selection(tmp_path, write_jsonl, 2)
    source = (_request(0), _request(1))
    factory = (
        (lambda plan: InMemoryWorkloadFeed(source, plan))
        if adapter == "memory"
        else (lambda plan: SqliteWorkloadFeed(selection, plan))
    )
    feed = factory(FeedPlan(rank_count=2, max_units=2, max_bytes=4096))
    try:
        assert len(await feed.fetch_units_async()) == 2
        assert feed.exhausted() is False
        assert await feed.fetch_units_async() == []
        assert feed.exhausted() is True
    finally:
        await feed.close()

    empty = factory(FeedPlan(rank_count=0, cycle=True))
    try:
        assert empty.exhausted() is True
        assert await empty.fetch_units_async() == []
    finally:
        await empty.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter", ["memory", "sqlite"])
async def test_feed_enforces_count_mb_and_body_free_oversize_diagnostics(
    adapter: str, tmp_path: Path, write_jsonl
) -> None:
    selection = _selection(tmp_path, write_jsonl, 3)
    source = tuple(_request(index) for index in range(3))
    factory = (
        (lambda plan: InMemoryWorkloadFeed(source, plan))
        if adapter == "memory"
        else (lambda plan: SqliteWorkloadFeed(selection, plan))
    )
    feed = factory(FeedPlan(max_units=2, max_bytes=4096))

    try:
        units = await feed.fetch_units_async(99, 99_999)
        diagnostics = feed.diagnostics
    finally:
        await feed.close()

    assert len(units) == diagnostics.prefetch_units_high_water == 2
    assert 0 < diagnostics.prefetch_mb_high_water <= 4096 / (1024 * 1024)
    assert diagnostics.feeder_wait_s > 0
    with pytest.raises(FrozenInstanceError):
        diagnostics.prefetch_units_high_water = 99

    oversize = factory(FeedPlan(max_units=1, max_bytes=1))
    try:
        with pytest.raises(MemoryError) as captured:
            await oversize.fetch_units_async()
    finally:
        await oversize.close()
    message = str(captured.value)
    assert "unit_id='request-00'" in message
    assert "observed_mb=" in message and "configured_mb=" in message
    assert "messages" not in message and "response" not in message


@pytest.mark.asyncio
async def test_sqlite_feed_opens_read_only_databases_on_its_worker_thread(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    selection = _selection(tmp_path, write_jsonl, 2)
    event_loop_thread = threading.get_ident()
    connections: list[tuple[int, str]] = []
    worker_threads: list[int] = []
    connect = sqlite3.connect

    def recording_connect(database, *args, **kwargs):
        connections.append((threading.get_ident(), str(database)))
        worker_threads.append(threading.get_ident())
        time.sleep(0.02)
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(feed_module.sqlite3, "connect", recording_connect)
    feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=1, max_bytes=4096))
    progressed = asyncio.Event()

    async def heartbeat() -> None:
        await asyncio.sleep(0.001)
        progressed.set()

    try:
        units, _ = await asyncio.gather(feed.fetch_units_async(), heartbeat())
    finally:
        await feed.close()

    assert len(units) == 1 and progressed.is_set()
    assert connections == [
        (
            connections[0][0],
            f"file:{Path(selection.prepared_store_uri).resolve()}?mode=ro",
        )
    ]
    assert connections[0][0] == worker_threads[0] != event_loop_thread


@pytest.mark.asyncio
async def test_sqlite_feed_opens_only_prepared_workload_read_only(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    selection = _selection(tmp_path, write_jsonl, 1)
    write_errors: list[sqlite3.OperationalError] = []
    connect = sqlite3.connect

    def checking_connect(*args, **kwargs):
        return _ReadOnlyPreparedProxy(connect(*args, **kwargs), write_errors)

    monkeypatch.setattr(feed_module.sqlite3, "connect", checking_connect)
    feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=1, max_bytes=4096))
    try:
        assert len(await feed.fetch_units_async()) == 1
    finally:
        await feed.close()

    assert write_errors == []


@pytest.mark.asyncio
async def test_feed_does_not_reopen_selection_or_prepared_dataset(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _selection(tmp_path, write_jsonl, 2)
    Path(selection.selection_store_uri).unlink()

    feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=2, max_bytes=4096))
    try:
        units = await feed.fetch_units_async()
    finally:
        await feed.close()

    assert [unit.unit_id for unit in units] == ["request-00", "request-01"]


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_kind", ["success", "consumer-failure", "cancellation"])
async def test_feed_closes_sqlite_once_for_every_consumer_exit(
    exit_kind: str, tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    selection = _selection(tmp_path, write_jsonl, 1)
    close_calls = 0
    connect = sqlite3.connect

    def record_close() -> None:
        nonlocal close_calls
        close_calls += 1

    def recording_connect(*args, **kwargs):
        return _ConnectionProxy(connect(*args, **kwargs), record_close)

    monkeypatch.setattr(feed_module.sqlite3, "connect", recording_connect)
    feed = SqliteWorkloadFeed(
        selection, FeedPlan(max_units=1, max_bytes=4096)
    )
    fetched = asyncio.Event()

    async def consume() -> None:
        try:
            await feed.fetch_units_async()
            fetched.set()
            if exit_kind == "consumer-failure":
                raise LookupError("consumer stopped")
            if exit_kind == "cancellation":
                await asyncio.Event().wait()
        finally:
            await feed.close()

    task = asyncio.create_task(consume())
    if exit_kind == "cancellation":
        await fetched.wait()
        task.cancel()
    expected = {"consumer-failure": LookupError, "cancellation": asyncio.CancelledError}.get(
        exit_kind
    )
    if expected is None:
        await task
    else:
        with pytest.raises(expected):
            await task
    await feed.close()
    assert close_calls == 1
    with pytest.raises(RuntimeError, match="closed"):
        await feed.fetch_units_async()


@pytest.mark.asyncio
async def test_feed_cancellation_during_lazy_open_still_closes_sqlite_once(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    selection = _selection(tmp_path, write_jsonl, 1)
    opening = threading.Event()
    close_calls = 0
    connect = sqlite3.connect

    def record_close() -> None:
        nonlocal close_calls
        close_calls += 1

    def slow_connect(*args, **kwargs):
        opening.set()
        time.sleep(0.02)
        return _ConnectionProxy(connect(*args, **kwargs), record_close)

    monkeypatch.setattr(feed_module.sqlite3, "connect", slow_connect)
    feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=1, max_bytes=4096))
    fetch = asyncio.create_task(feed.fetch_units_async())
    await asyncio.to_thread(opening.wait)
    fetch.cancel()
    with pytest.raises(asyncio.CancelledError):
        await fetch

    await feed.close()

    assert close_calls == 1


@pytest.mark.asyncio
async def test_sqlite_feed_high_water_depends_on_plan_not_prepared_size(
    tmp_path: Path, write_jsonl
) -> None:
    selections = tuple(_selection(tmp_path, write_jsonl, count) for count in (8, 8000))
    observed, peaks = [], []
    for selection in selections:
        gc.collect()
        tracemalloc.start()
        feed = SqliteWorkloadFeed(
            selection,
            FeedPlan(max_units=3, max_bytes=4096),
        )
        try:
            assert len(await feed.fetch_units_async(10_000, 10_000_000)) == 3
            observed.append(feed.diagnostics)
        finally:
            await feed.close()
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            peaks.append(peak)

    assert [item.prefetch_units_high_water for item in observed] == [3, 3]
    assert all(item.prefetch_mb_high_water <= 4096 / (1024 * 1024) for item in observed)
    assert peaks[1] <= peaks[0] + 256 * 1024


@pytest.mark.asyncio
async def test_background_producer_refills_bounded_queue_while_consumer_is_idle() -> None:
    plan = FeedPlan(max_units=3, max_bytes=4096)
    feed = InMemoryWorkloadFeed(tuple(_request(index) for index in range(8)), plan)
    try:
        first = await feed.fetch_units_async(1, 4096)
        for _ in range(100):
            if feed.diagnostics.queue_units == 3:
                break
            await asyncio.sleep(0)
        diagnostics = feed.diagnostics
    finally:
        await feed.close()

    assert len(first) == 1
    assert diagnostics.queue_units == diagnostics.prefetch_units_high_water == 3
    assert 0 < diagnostics.queue_bytes <= plan.max_bytes
    assert diagnostics.producer_rows_per_s > 0
    assert diagnostics.consumer_rows_per_s > 0


@pytest.mark.asyncio
async def test_prime_accepts_effective_byte_watermark_when_next_unit_does_not_fit() -> None:
    feed = InMemoryWorkloadFeed(
        (_request(0, serialized_bytes=6), _request(1, serialized_bytes=6)),
        FeedPlan(max_units=2, max_bytes=10),
    )
    try:
        await asyncio.wait_for(feed.prime(), timeout=0.2)
        diagnostics = feed.diagnostics
    finally:
        await feed.close()

    assert diagnostics.queue_units == 1
    assert diagnostics.queue_bytes == 6


@pytest.mark.asyncio
async def test_session_unit_prefetches_all_turns_and_counts_their_bytes(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _session_selection(tmp_path, write_jsonl)
    feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=1, max_bytes=4096))
    try:
        session = (await feed.fetch_units_async())[0]
    finally:
        await feed.close()

    assert [turn.ordinal for turn in session.turns] == [0, 1]
    assert [turn.request.input.messages[-1].content for turn in session.turns] == [
        "question-a-0",
        "question-a-1",
    ]
    assert session.serialized_bytes > sum(
        len(turn.request.source_request_id) for turn in session.turns
    )


@pytest.mark.asyncio
async def test_qualified_feed_raises_immediately_when_runtime_queue_starves() -> None:
    class SlowFeed(InMemoryWorkloadFeed):
        def _next_unit(self):
            time.sleep(0.02)
            return super()._next_unit()

    feed = SlowFeed(tuple(_request(index) for index in range(2)), FeedPlan(max_units=1))
    try:
        await feed.prime()
        feed.enforce_no_starvation()
        assert len(await feed.fetch_units_async()) == 1
        with pytest.raises(RuntimeError, match="Input Starvation"):
            await feed.fetch_units_async()
    finally:
        await feed.close()

    assert feed.diagnostics.feed_starvation_count == 1
