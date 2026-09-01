import asyncio
from dataclasses import dataclass
from pathlib import Path
import time

import pyarrow as pa

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.dataset_cache import DatasetCache
from perf_benchmark.pipeline.datasets import (
    BatchPolicy,
    LocalDatasetPlan,
    LocalDatasetSource,
    SOURCE_ORDER_COLUMN,
    split_record_batch,
)


def test_record_batch_is_split_by_byte_budget() -> None:
    batch = pa.RecordBatch.from_pylist([
        {"text": "x" * 1024, "order": index} for index in range(10)
    ])
    policy = BatchPolicy(128, 2500, 4000, 1)
    parts = list(split_record_batch(batch, policy))
    assert sum(part.num_rows for part in parts) == 10
    assert all(part.nbytes <= 4000 or part.num_rows == 1 for part in parts)


@dataclass
class _Concurrency:
    active: int = 0
    maximum: int = 0


class _FileBackend:
    def __init__(self, files: tuple[Path, ...], state: _Concurrency) -> None:
        self.files = iter(files)
        self.state = state

    def open(self) -> pa.Schema:
        return pa.schema([pa.field("value", pa.int64())])

    def next_batch(self) -> pa.RecordBatch | None:
        try:
            path = next(self.files)
        except StopIteration:
            return None
        self.state.active += 1
        self.state.maximum = max(self.state.maximum, self.state.active)
        try:
            time.sleep(0.02)
            return pa.record_batch([[int(path.read_text())]], names=["value"])
        finally:
            self.state.active -= 1

    def close(self) -> None:
        pass


async def _read_rows(source: LocalDatasetSource) -> list[dict]:
    try:
        return [
            row
            async for batch in source.batches()
            for row in batch.to_pylist()
        ]
    finally:
        await source.close()


async def test_local_dataset_source_builds_parallel_cache_and_reuses_it(
    tmp_path,
    stage_context,
) -> None:
    files = tuple(tmp_path / f"{index}.txt" for index in range(8))
    for index, path in enumerate(files):
        path.write_text(str(index))
    state = _Concurrency()
    plan = LocalDatasetPlan(
        source_kind="fixture",
        files=files,
        identity={"format": "fixture"},
        infer_schema=lambda: pa.schema([pa.field("value", pa.int64())]),
        open_shard=lambda shard, schema, memory: _FileBackend(shard, state),
    )
    first_run = Run(name="cache-miss")
    ctx = stage_context("loader", run=first_run)
    ctx.run.config["streaming"]["dataset_cache"] = True
    cache = DatasetCache(tmp_path / "cache")

    first = await LocalDatasetSource.open(plan, ctx, cache=cache)
    first_schema = first.schema
    first_rows = await _read_rows(first)
    first_events = first_run.event_counts["loader.batch.loaded"]

    assert [row["value"] for row in first_rows] == list(range(8))
    assert [row[SOURCE_ORDER_COLUMN] for row in first_rows] == list(range(8))
    assert state.maximum > 1

    def fail():
        raise AssertionError("cache hit must not open the source backend")

    cached_plan = LocalDatasetPlan(
        source_kind="fixture",
        files=files,
        identity={"format": "fixture"},
        infer_schema=fail,
        open_shard=lambda shard, schema, memory: fail(),
    )
    cached_run = Run(name="cache-hit")
    cached_ctx = stage_context("loader", run=cached_run)
    cached_ctx.run.config["streaming"]["dataset_cache"] = True
    second = await LocalDatasetSource.open(cached_plan, cached_ctx, cache=cache)
    assert second.schema.equals(first_schema)
    second_rows = await _read_rows(second)

    assert second_rows == first_rows
    assert cached_run.event_counts["loader.batch.loaded"] == first_events

    disabled_run = Run(name="cache-disabled")
    disabled_ctx = stage_context("loader", run=disabled_run)
    disabled = await LocalDatasetSource.open(plan, disabled_ctx, cache=cache)
    assert disabled.schema.equals(first_schema)
    disabled_rows = await _read_rows(disabled)

    assert disabled_rows == first_rows
    assert disabled_run.event_counts["loader.batch.loaded"] == first_events


async def test_local_dataset_source_cancel_cleans_unpublished_shards(
    tmp_path,
    stage_context,
) -> None:
    files = tuple(tmp_path / f"{index}.txt" for index in range(40))
    for index, path in enumerate(files):
        path.write_text(str(index))
    state = _Concurrency()
    plan = LocalDatasetPlan(
        source_kind="fixture",
        files=files,
        identity={"format": "fixture"},
        infer_schema=lambda: pa.schema([pa.field("value", pa.int64())]),
        open_shard=lambda shard, schema, memory: _FileBackend(shard, state),
    )
    ctx = stage_context("loader", run=Run(name="cancel"))
    ctx.run.config["streaming"]["dataset_cache"] = True
    cache = DatasetCache(tmp_path / "cache")
    source = await LocalDatasetSource.open(plan, ctx, cache=cache)
    stream = source.batches()

    await anext(stream)
    await stream.aclose()
    await asyncio.wait_for(source.close(), timeout=2)
    await source.close()

    assert not any(
        (entry / "complete").is_file()
        for entry in cache.entries.iterdir()
        if entry.is_dir()
    )


async def test_concurrent_sources_build_one_cache_entry(
    tmp_path,
    stage_context,
) -> None:
    files = tuple(tmp_path / f"{index}.txt" for index in range(4))
    for index, path in enumerate(files):
        path.write_text(str(index))
    state = _Concurrency()
    schema_calls = 0

    def infer_schema() -> pa.Schema:
        nonlocal schema_calls
        schema_calls += 1
        return pa.schema([pa.field("value", pa.int64())])

    plan = LocalDatasetPlan(
        source_kind="fixture",
        files=files,
        identity={"format": "fixture"},
        infer_schema=infer_schema,
        open_shard=lambda shard, schema, memory: _FileBackend(shard, state),
    )
    cache = DatasetCache(tmp_path / "cache")

    async def read(name: str) -> list[dict]:
        ctx = stage_context("loader", run=Run(name=name))
        ctx.run.config["streaming"]["dataset_cache"] = True
        source = await LocalDatasetSource.open(plan, ctx, cache=cache)
        return await _read_rows(source)

    first, second = await asyncio.gather(read("first"), read("second"))

    assert first == second
    assert schema_calls == 1
    assert len([
        entry
        for entry in cache.entries.iterdir()
        if (entry / "complete").is_file()
    ]) == 1
