from __future__ import annotations

import json
import os
from pathlib import Path
from time import perf_counter

import pytest
from tokenizers import Tokenizer

from perf_benchmark.core.models import Run
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.payloads import PayloadStore
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.normalization.openai_messages import (
    OpenAIMessagesNormalization,
)
from perf_benchmark.plugins.selector.token_length import TokenLengthSelector
from perf_benchmark.runtime.cancellation import CancellationToken

SWE_BENCH = Path(
    "/Users/zcw/Downloads/sangfor/性能测试工具/"
    "swe_bench_openai_new_matched_v6"
)
OPEN_QA = Path("/Users/zcw/Downloads/sangfor/性能测试工具/open_qa.jsonl")
TOKENIZER = (
    Path(__file__).resolve().parents[2]
    / "repository/tokenizer/qwen3-5/tokenizer.json"
)
BASELINE_SECONDS = 153.7

pytestmark = [
    pytest.mark.real_dataset_performance,
    pytest.mark.skipif(
        os.getenv("PERF_BENCHMARK_REAL_DATASET_PERFORMANCE") != "1",
        reason=(
            "set PERF_BENCHMARK_REAL_DATASET_PERFORMANCE=1 to benchmark "
            "the local SWE dataset"
        ),
    ),
]


def _context(
    run: Run,
    tmp_path: Path,
) -> tuple[RunContext, EventDispatcher]:
    events = EventDispatcher(
        run,
        HookRegistry(),
        {},
        HookContext(run.id, run.name, tmp_path),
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
            "loader": {
                "plugin": "hf-datasets",
                "settings": {
                    "dataset": "json",
                    "data_files": str(SWE_BENCH),
                    "split": "train",
                    "cache_dir": str(tmp_path.parent / "dataset-cache"),
                },
            },
            "normalization": {
                "plugin": "openai-messages",
                "settings": {"multi_turn": False},
            },
            "selector": {
                "plugin": "token-length",
                "settings": {
                    "input_tokens_gt": 0,
                    "output_tokens_lt": 100_000,
                    "limit": 10,
                },
            },
        },
    }
    return RunContext(
        run.id,
        run.name,
        config,
        tmp_path,
        events,
        CancellationToken(),
        PayloadStore(tmp_path),
    ), events


async def _consume(
    tmp_path: Path,
    *,
    select: bool,
) -> tuple[float, int]:
    run = Run(name="swe-normalization-performance")
    context, events = _context(run, tmp_path)
    source = None
    stream = None
    started = perf_counter()
    try:
        source = await HFDatasetsLoader().open(run, context.stage("loader"))
        normalized = OpenAIMessagesNormalization().transform(
            source,
            run,
            context.stage("normalization"),
        )
        stream = (
            TokenLengthSelector().select(
                normalized,
                run,
                context.stage("selector"),
            )
            if select
            else normalized
        )
        rows = 0
        async for batch in stream:
            rows += batch.num_rows
        await context.payloads.seal_requests()
        return perf_counter() - started, rows
    finally:
        if stream is not None:
            await stream.aclose()
        if source is not None:
            await source.close()
        await context.payloads.close()
        await events.close()


async def test_swe_normalization_and_cache_hit_preparation(tmp_path) -> None:
    if not SWE_BENCH.is_dir():
        pytest.skip(f"local fixture does not exist: {SWE_BENCH}")

    normalization_seconds, rows = await _consume(
        tmp_path / "normalization",
        select=False,
    )
    assert rows == 9_600
    assert normalization_seconds <= 30
    assert BASELINE_SECONDS / normalization_seconds >= 5

    preparation_seconds, selected_rows = await _consume(
        tmp_path / "selection",
        select=True,
    )
    assert selected_rows == 10
    assert preparation_seconds <= 35


def test_openqa_batch_tokenizer_is_faster_than_record_encoding() -> None:
    if not OPEN_QA.is_file() or not TOKENIZER.is_file():
        pytest.skip("local OpenQA fixture or tokenizer does not exist")
    texts = []
    with OPEN_QA.open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            texts.extend((record["question"], record["chatgpt_answers"][0]))
    texts *= 5
    tokenizer = Tokenizer.from_file(str(TOKENIZER))

    started = perf_counter()
    for text in texts:
        tokenizer.encode(text, add_special_tokens=False)
    sequential_seconds = perf_counter() - started

    started = perf_counter()
    for offset in range(0, len(texts), 128):
        tokenizer.encode_batch(
            texts[offset:offset + 128],
            add_special_tokens=False,
        )
    batch_seconds = perf_counter() - started

    assert sequential_seconds / batch_seconds >= 2
