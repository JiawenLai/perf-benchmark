from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import PayloadRef, PayloadStore
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.normalization.gsm8k import GSM8KNormalization
from perf_benchmark.plugins.normalization.openai_messages import (
    OpenAIMessagesNormalization,
)
from perf_benchmark.runtime.cancellation import CancellationToken

DATA_ROOT = Path("/Users/zcw/Downloads/sangfor/性能测试工具")
GSM8K = DATA_ROOT / "gsm8k"
OPEN_QA = DATA_ROOT / "open_qa.jsonl"
SWE_BENCH = DATA_ROOT / "swe_bench_openai_new_matched_v6"
TOKENIZER = Path(__file__).resolve().parents[2] / "repository/tokenizer/qwen3-5/tokenizer.json"
MAX_BATCH_BYTES = 64 * 1024 * 1024

pytestmark = [
    pytest.mark.real_dataset,
    pytest.mark.skipif(
        os.getenv("PERF_BENCHMARK_REAL_DATASET") != "1",
        reason="set PERF_BENCHMARK_REAL_DATASET=1 to scan local datasets",
    ),
]


@dataclass(frozen=True, slots=True)
class ScanResult:
    rows: int
    batches: int
    arrow_bytes: int
    max_batch_bytes: int
    first_order: int | None
    last_order: int | None
    columns: tuple[str, ...]
    loaded_events: int


async def _scan(loader, settings: dict, tmp_path: Path) -> ScanResult:
    run = Run(name="real-loader-dataset")
    events = EventDispatcher(
        run,
        HookRegistry(),
        {},
        HookContext(run.id, run.name, tmp_path),
    )
    config = {
        "streaming": {
            "reader_batch_rows": 128,
            "target_batch_bytes": "16MiB",
            "max_batch_bytes": "64MiB",
            "prefetch_batches": 1,
            "memory_limit": "512MB",
            "temp_directory": str(tmp_path / "duckdb"),
        },
        "pipeline": {
            "loader": {
                "plugin": type(loader).__name__,
                "settings": settings,
            }
        },
    }
    payloads = PayloadStore(tmp_path)
    context = RunContext(
        run.id,
        run.name,
        config,
        tmp_path,
        events,
        CancellationToken(),
        payloads,
    )
    source = None
    try:
        source = await loader.open(run, context.stage("loader"))
        rows = 0
        batches = 0
        arrow_bytes = 0
        max_batch_bytes = 0
        first_order = None
        last_order = None
        async for batch in source.batches():
            rows += batch.num_rows
            batches += 1
            arrow_bytes += batch.nbytes
            max_batch_bytes = max(max_batch_bytes, batch.nbytes)
            order = batch.column(batch.schema.get_field_index(SOURCE_ORDER_COLUMN))
            if first_order is None:
                first_order = int(order[0].as_py())
            last_order = int(order[-1].as_py())
        return ScanResult(
            rows,
            batches,
            arrow_bytes,
            max_batch_bytes,
            first_order,
            last_order,
            tuple(source.schema.names),
            run.event_counts.get("loader.batch.loaded", 0),
        )
    finally:
        if source is not None:
            await source.close()
        await payloads.close()
        await events.close()


async def _normalize_first(
    loader,
    loader_settings: dict,
    normalizer,
    normalization_settings: dict,
    tmp_path: Path,
):
    run = Run(name="real-normalization-dataset")
    events = EventDispatcher(
        run, HookRegistry(), {}, HookContext(run.id, run.name, tmp_path)
    )
    config = {
        "streaming": {
            "reader_batch_rows": 32,
            "target_batch_bytes": "16MiB",
            "max_batch_bytes": "64MiB",
            "prefetch_batches": 1,
            "memory_limit": "512MB",
            "temp_directory": str(tmp_path / "duckdb"),
        },
        "pipeline": {
            "loader": {"plugin": "fixture", "settings": loader_settings},
            "normalization": {
                "plugin": "fixture",
                "settings": normalization_settings,
            },
        },
    }
    payloads = PayloadStore(tmp_path)
    context = RunContext(
        run.id,
        run.name,
        config,
        tmp_path,
        events,
        CancellationToken(),
        payloads,
    )
    source = await loader.open(run, context.stage("loader"))
    stream = normalizer.transform(source, run, context.stage("normalization"))
    try:
        batch = await anext(stream)
        row = batch.to_pylist()[0]
        ref = PayloadRef(row["request_payload_ref"], row["request_payload_bytes"])
        await stream.aclose()
        await payloads.seal_requests()
        payload = b"".join([chunk async for chunk in payloads.read(ref)])
        return batch, row, payload
    finally:
        await stream.aclose()
        await source.close()
        await payloads.close()
        await events.close()


def _require(path: Path) -> None:
    if not path.exists():
        pytest.skip(f"local fixture does not exist: {path}")


async def test_gsm8k_parquet_loader(tmp_path) -> None:
    _require(GSM8K)
    files = sorted(str(path) for path in GSM8K.glob("*/*.parquet"))
    assert len(files) == 4
    result = await _scan(
        HFDatasetsLoader(),
        {"dataset": "parquet", "data_files": files, "split": "train"},
        tmp_path,
    )
    assert result.rows == 17_584
    assert result.columns == ("question", "answer", SOURCE_ORDER_COLUMN)
    _assert_bounded_and_ordered(result)


async def test_openqa_jsonl_loader(tmp_path) -> None:
    _require(OPEN_QA)
    result = await _scan(
        HFDatasetsLoader(),
        {"dataset": "json", "data_files": [str(OPEN_QA)], "split": "train"},
        tmp_path,
    )
    assert result.rows == 3_293
    assert result.columns == (
        "question",
        "human_answers",
        "chatgpt_answers",
        SOURCE_ORDER_COLUMN,
    )
    _assert_bounded_and_ordered(result)


async def test_swe_bench_json_directory_loader(tmp_path) -> None:
    _require(SWE_BENCH)
    result = await _scan(
        HFDatasetsLoader(),
        {
            "dataset": "json",
            "data_files": str(SWE_BENCH),
            "split": "train",
            "cache_dir": str(tmp_path / "cache"),
        },
        tmp_path,
    )
    assert result.rows == 9_600
    assert result.columns == (
        "id",
        "usage",
        "messages",
        "created",
        "response_body_content",
        "token_name",
        "tools",
        SOURCE_ORDER_COLUMN,
    )
    _assert_bounded_and_ordered(result)


async def test_gsm8k_real_first_batch_normalizes(tmp_path) -> None:
    _require(GSM8K)
    _require(TOKENIZER)
    batch, row, payload = await _normalize_first(
        HFDatasetsLoader(),
        {
            "dataset": "parquet",
            "data_files": [str(GSM8K / "main/test-00000-of-00001.parquet")],
            "split": "train",
        },
        GSM8KNormalization(),
        {"tokenizer_path": str(TOKENIZER)},
        tmp_path,
    )
    assert batch.schema.equals(CANONICAL_SCHEMA)
    assert row["input_kind"] == "chat"
    assert row["reference_output_tokens"] > 0
    assert b"\\\\boxed{}" in payload


async def test_swe_real_first_batch_normalizes_openai_snapshot(tmp_path) -> None:
    _require(SWE_BENCH)
    batch, row, payload = await _normalize_first(
        HFDatasetsLoader(),
        {
            "dataset": "json",
            "data_files": str(SWE_BENCH),
            "split": "train",
            "cache_dir": str(tmp_path / "cache"),
        },
        OpenAIMessagesNormalization(),
        {"multi_turn": False},
        tmp_path,
    )
    assert batch.schema.equals(CANONICAL_SCHEMA)
    assert row["context_mode"] == "snapshot"
    assert row["estimated_input_tokens"] > 0
    assert row["reference_output_tokens"] > 0
    assert b'"messages"' in payload and b'"tools"' in payload


def _assert_bounded_and_ordered(result: ScanResult) -> None:
    assert result.rows > 0
    assert result.batches > 0
    assert result.arrow_bytes > 0
    assert result.max_batch_bytes <= MAX_BATCH_BYTES
    assert result.first_order == 0
    assert result.last_order == result.rows - 1
    assert result.loaded_events == result.batches
