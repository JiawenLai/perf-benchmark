from __future__ import annotations

import asyncio
import gc
import sqlite3
import threading
import tracemalloc
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

import perf_benchmark.datasets.pipeline.cursor as cursor_module

from perf_benchmark.core.models import (
    ChatInput,
    IndependentRequest,
    Message,
    RequestTemplate,
    FeedPlan,
)
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline.feed import (
    InMemoryWorkloadFeed,
    SqliteWorkloadFeed,
    WorkloadFeed,
)
from perf_benchmark.datasets.pipeline.sampling import SamplingConfig, SamplingService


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
    return SamplingService(tmp_path / f"selections-{count}").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id=f"feed-run-{count}",
    )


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
    connect = sqlite3.connect

    def recording_connect(database, *args, **kwargs):
        connections.append((threading.get_ident(), str(database)))
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(cursor_module.sqlite3, "connect", recording_connect)
    feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=1, max_bytes=4096))
    try:
        assert len(await feed.fetch_units_async()) == 1
    finally:
        await feed.close()

    assert connections == [
        (
            connections[0][0],
            f"file:{Path(selection.selection_store_uri).resolve()}?mode=ro",
        )
    ]
    assert connections[0][0] != event_loop_thread


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_kind", ["success", "consumer-failure", "cancellation"])
async def test_feed_close_is_idempotent_for_every_consumer_exit(exit_kind: str) -> None:
    feed = InMemoryWorkloadFeed((_request(0),), FeedPlan(max_units=1, max_bytes=64))

    async def consume() -> None:
        try:
            await feed.fetch_units_async()
            if exit_kind == "consumer-failure":
                raise LookupError("consumer stopped")
            if exit_kind == "cancellation":
                await asyncio.Event().wait()
        finally:
            await feed.close()

    task = asyncio.create_task(consume())
    if exit_kind == "cancellation":
        await asyncio.sleep(0)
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
    with pytest.raises(RuntimeError, match="closed"):
        await feed.fetch_units_async()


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
