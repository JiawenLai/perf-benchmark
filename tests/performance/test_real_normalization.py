from __future__ import annotations

from perf_benchmark.pipeline.contracts import LoaderPlugin, NormalizationPlugin, SelectorPlugin
from typing import Any

import json
import os
from pathlib import Path
from time import perf_counter

import pytest
from perf_benchmark.core.tokenization import ModelTokenizer

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry
from perf_benchmark.runtime.events import EventDispatcher
from perf_benchmark.pipeline.context import (
    LoaderContext, NormalizationContext, RunContext, SelectorContext,
)
from perf_benchmark.pipeline.preparation.datasets import LoaderHost
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost, SelectorHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.runtime.cancellation import CancellationToken

SWE_BENCH = Path(
    "/Users/zcw/Downloads/sangfor/性能测试工具/"
    "swe_bench_openai_new_matched_v6"
)
OPEN_QA = Path("/Users/zcw/Downloads/sangfor/性能测试工具/open_qa.jsonl")
TOKENIZER = (
    Path(__file__).resolve().parents[2]
    / "repository/tokenizer/qwen3-5"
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
    config: dict[str, Any] = {
        "pipeline": {
            "loader": {
                "plugin": "hf-datasets",
                "settings": {
                    "dataset": "json",
                    "data_files": str(SWE_BENCH),
                    "split": "train",
                    "cache_dir": str(tmp_path.parent / "dataset-cache"),
                    "batch_rows": 32,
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
    registry = create_registry()
    bindings = {
        stage: registry.bind(
            stage,
            config["pipeline"][stage]["plugin"],
            config["pipeline"][stage]["settings"],
        )
        for stage in ("loader", "normalization", "selector")
    }
    return RunContext(
        bindings,
        tmp_path,
        events,
        CancellationToken(),
        BlobStore(),
    ), events


async def _consume(
    tmp_path: Path,
    *,
    select: bool,
) -> tuple[float, int]:
    run = Run(name="swe-normalization-performance")
    context, events = _context(run, tmp_path)
    loader_plugin = context.binding("loader").plugin
    normalization_plugin = context.binding("normalization").plugin
    selector_plugin = context.binding("selector").plugin
    assert isinstance(loader_plugin, LoaderPlugin)
    assert isinstance(normalization_plugin, NormalizationPlugin)
    assert isinstance(selector_plugin, SelectorPlugin)
    source = None
    normalized = None
    started = perf_counter()
    try:
        loader = LoaderHost(loader_plugin, events=events)
        normalizer = NormalizationHost(
            normalization_plugin,
            run_id=run.id,
            payloads=context.payloads,
            events=events,
        )
        source = await loader.open(LoaderContext(context.base_dir, context.cancellation))
        normalized = normalizer.transform(source, NormalizationContext(context.base_dir, context.cancellation))
        batches = [batch async for batch in normalized]
        if select:
            async def metadata():
                for batch in batches:
                    yield batch

            selector = SelectorHost(selector_plugin, events=events)
            selected = await selector.select(metadata(), SelectorContext(context.cancellation))
            rows = sum(batch.num_rows for batch in selected.batches)
        else:
            rows = sum(batch.num_rows for batch in batches)
        context.payloads.seal()
        return perf_counter() - started, rows
    finally:
        if normalized is not None:
            await normalized.aclose()
        if source is not None:
            await source.close()
        context.payloads.close()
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
    if not OPEN_QA.is_file() or not TOKENIZER.is_dir():
        pytest.skip("local OpenQA fixture or tokenizer does not exist")
    texts = []
    with OPEN_QA.open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            texts.extend((record["question"], record["chatgpt_answers"][0]))
    texts *= 5
    tokenizer = ModelTokenizer(TOKENIZER)

    started = perf_counter()
    for text in texts:
        tokenizer.encode(text)
    sequential_seconds = perf_counter() - started

    started = perf_counter()
    for offset in range(0, len(texts), 128):
        tokenizer.count_batch(texts[offset:offset + 128])
    batch_seconds = perf_counter() - started

    assert sequential_seconds / batch_seconds >= 2
