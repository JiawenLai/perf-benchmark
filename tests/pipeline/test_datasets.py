from dataclasses import dataclass
from pathlib import Path
import time

import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.dataset_cache import DatasetCache
from perf_benchmark.pipeline.datasets import (
    BatchPolicy,
    LocalDatasetPlan,
    LocalDatasetSource,
    SOURCE_ORDER_COLUMN,
    split_record_batch,
)
from perf_benchmark.pipeline.streaming import dataset_cache_enabled


def test_record_batch_is_split_by_byte_budget() -> None:
    batch = pa.RecordBatch.from_pylist([
        {"text": "x" * 1024, "order": index} for index in range(10)
    ])
    policy = BatchPolicy(128, 2500, 4000, 1)
    parts = list(split_record_batch(batch, policy))
    assert sum(part.num_rows for part in parts) == 10
    assert all(part.nbytes <= 4000 or part.num_rows == 1 for part in parts)


def test_dataset_cache_is_enabled_by_default_and_can_be_disabled() -> None:
    assert dataset_cache_enabled({}) is True
    assert dataset_cache_enabled({"streaming": {"dataset_cache": False}}) is False


def test_dataset_cache_setting_requires_boolean() -> None:
    with pytest.raises(TypeError, match="streaming.dataset_cache must be a boolean"):
        dataset_cache_enabled({"streaming": {"dataset_cache": "false"}})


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
        library_version="1",
        infer_schema=lambda: pa.schema([pa.field("value", pa.int64())]),
        open_shard=lambda shard, schema, memory: _FileBackend(shard, state),
    )
    ctx = stage_context("loader", run=Run(name="cache-miss"))
    ctx.run.config["streaming"]["dataset_cache"] = True
    cache = DatasetCache(tmp_path / "cache")

    first = await LocalDatasetSource.open(plan, ctx, cache=cache)
    first_rows = await _read_rows(first)

    assert [row["value"] for row in first_rows] == list(range(8))
    assert [row[SOURCE_ORDER_COLUMN] for row in first_rows] == list(range(8))
    assert state.maximum > 1

    def fail():
        raise AssertionError("cache hit must not open the source backend")

    cached_plan = LocalDatasetPlan(
        source_kind="fixture",
        files=files,
        identity={"format": "fixture"},
        library_version="1",
        infer_schema=fail,
        open_shard=lambda shard, schema, memory: fail(),
    )
    cached_ctx = stage_context("loader", run=Run(name="cache-hit"))
    cached_ctx.run.config["streaming"]["dataset_cache"] = True
    second = await LocalDatasetSource.open(cached_plan, cached_ctx, cache=cache)
    second_rows = await _read_rows(second)

    assert second_rows == first_rows
