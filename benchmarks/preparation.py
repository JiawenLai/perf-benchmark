"""Measure local OpenAI-message preparation; reuse --cache-dir to measure a hit."""

from __future__ import annotations

from perf_benchmark.pipeline.contracts import LoaderPlugin, NormalizationPlugin, SelectorPlugin
from typing import Any

import argparse
import asyncio
import json
from pathlib import Path
import resource
import sys
from time import perf_counter

from perf_benchmark.core.models import Run, Trial
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry
from perf_benchmark.runtime.events import EventDispatcher
from perf_benchmark.pipeline.context import (
    LoaderContext, NormalizationContext, RunContext, SelectorContext,
)
from perf_benchmark.pipeline.preparation.datasets import LoaderHost
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.pipeline.preparation.streaming import (
    NormalizationHost,
    PreparedCorpus,
    SelectorHost,
    _decode_session_plans,
)
from perf_benchmark.plugins import create_registry
from perf_benchmark.runtime.cancellation import CancellationToken


class TimedSource:
    def __init__(self, source):
        self.source = source
        self.schema = source.schema
        self.fingerprint = source.fingerprint
        self.read_seconds = 0.0

    async def close(self):
        await self.source.close()

    async def batches(self):
        stream = self.source.batches()
        while True:
            started = perf_counter()
            try:
                batch = await anext(stream)
            except StopAsyncIteration:
                return
            finally:
                self.read_seconds += perf_counter() - started
            yield batch


async def measure(args):
    run = Run(name="preparation-benchmark")
    config: dict[str, Any] = {
        "pipeline": {
            "loader": {
                "plugin": "hf-datasets",
                "settings": {
                    "dataset": "json",
                    "data_files": [str(args.data)],
                    "split": "train",
                    "cache_dir": str(args.cache_dir),
                    "batch_rows": args.batch_rows,
                },
            },
            "normalization": {"plugin": "openai-messages", "settings": {"multi_turn": False, "tokenizer_path": args.tokenizer_path}},
            "selector": {
                "plugin": "token-length",
                "settings": {
                    "input_tokens_gt": 0,
                    "output_tokens_lt": 100_000,
                    "limit": args.limit,
                },
            },
        }
    }
    events = EventDispatcher(run, HookRegistry(), {}, HookContext(run.id, run.name, Path.cwd()))
    registry = create_registry()
    bindings = {
        stage: registry.bind(
            stage,
            config["pipeline"][stage]["plugin"],
            config["pipeline"][stage].get("settings", {}),
        )
        for stage in ("loader", "normalization", "selector")
    }
    ctx = RunContext(
        bindings,
        Path.cwd(),
        events,
        CancellationToken(),
        BlobStore(),
    )
    loader_plugin = bindings["loader"].plugin
    normalization_plugin = bindings["normalization"].plugin
    selector_plugin = bindings["selector"].plugin
    assert isinstance(loader_plugin, LoaderPlugin)
    assert isinstance(normalization_plugin, NormalizationPlugin)
    assert isinstance(selector_plugin, SelectorPlugin)
    source = None
    started = perf_counter()
    try:
        if args.prepared_cache_dir is not None:
            from perf_benchmark.pipeline.preparation import cache

            cache.cache_root = lambda: args.prepared_cache_dir.resolve()

            class Lifecycle:
                async def start(self, stage):
                    pass

                async def finish(self, *stages, **data):
                    pass

            corpus = PreparedCorpus(ctx.payloads)
            await corpus.prepare(run, ctx, Lifecycle())
            prepared_at = perf_counter()
            sessions = corpus.materialize_sessions(Trial(id=run.id + ":benchmark-trial"))
            finished = perf_counter()
            return {
                "cache_hit": run.metadata["preparation_cache"]["hit"],
                "counts": run.counts,
                "selected_sessions": len(sessions),
                "selected_turns": sum(len(session.turns) for session in sessions),
                "prepare_s": prepared_at - started,
                "materialize_s": finished - prepared_at,
                "total_s": finished - started,
                "peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                / (1024**2 if sys.platform == "darwin" else 1024),
            }
        loader = LoaderHost(loader_plugin, events=events)
        normalizer = NormalizationHost(
            normalization_plugin,
            payloads=ctx.payloads,
            events=events,
        )
        selector = SelectorHost(selector_plugin, events=events)
        source = await loader.open(LoaderContext(ctx.base_dir, ctx.cancellation))
        opened = perf_counter()
        timed = TimedSource(source)
        batches = [
            batch
            async for batch in normalizer.transform(
                timed,
                NormalizationContext(ctx.base_dir, ctx.cancellation),
            )
        ]
        normalized = perf_counter()
        normalized_turns = sum(batch.num_rows for batch in batches)

        async def metadata():
            for batch in batches:
                yield batch

        selected = await selector.select(metadata(), SelectorContext(ctx.cancellation))
        selected_at = perf_counter()
        batches.clear()
        ctx.payloads.seal()
        plans = await asyncio.to_thread(_decode_session_plans, selected.batches)
        decoded = perf_counter()
        sessions = PreparedCorpus(ctx.payloads, plans).materialize_sessions(
            Trial(id="benchmark-trial")
        )
        finished = perf_counter()
        return {
            "cache": args.cache_state,
            "normalized_turns": normalized_turns,
            "selected_sessions": len(sessions),
            "selected_turns": sum(len(s.turns) for s in sessions),
            "loader_open_s": opened - started,
            "read_s": timed.read_seconds,
            "normalization_s": normalized - opened - timed.read_seconds,
            "selector_s": selected_at - normalized,
            "seal_decode_s": decoded - selected_at,
            "materialize_s": finished - decoded,
            "total_s": finished - started,
            "peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            / (1024**2 if sys.platform == "darwin" else 1024),
        }
    finally:
        if source is not None:
            await source.close()
        ctx.payloads.close()
        await events.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokenizer-path", type=str)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--cache-dir", required=True, type=Path)
    parser.add_argument("--cache-state", required=True, choices=("miss", "hit"))
    parser.add_argument("--batch-rows", type=int, default=32)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--prepared-cache-dir", type=Path,
                        help="Measure the production PreparedCorpus path using this persistent cache")
    print(json.dumps(asyncio.run(measure(parser.parse_args()))))
