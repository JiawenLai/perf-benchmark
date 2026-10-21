"""AC7 preparation and send-rate budgets for dataset.tool_content."""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import subprocess
import sys
import textwrap
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.preparation import cache as preparation_cache
from perf_benchmark.pipeline.preparation import tool_content as tool_content_module
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


ROWS = 100_000
REQUESTS = 10_000
CONCURRENCY = 32


def _dataset(path: Path, rows: int) -> None:
    message = {
        "messages": [
            {"role": "user", "content": "find a record"},
            {"role": "assistant", "content": "looking", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": "{\"q\": 1}"}},
                {"id": "c2", "type": "function", "function": {"name": "search", "arguments": "raw query"}},
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": "part a"},
            {"role": "tool", "tool_call_id": "c2", "content": "part b"},
            {"role": "user", "content": "thanks"},
        ],
        "tools": [
            {"type": "function", "function": {"name": "lookup", "description": "look up a record", "parameters": {}}},
            {"type": "function", "function": {"name": "search", "description": "search the record", "parameters": {}}},
        ],
        "tool_choice": "auto",
        "parallel_tool_calls": True,
    }
    with path.open("w", encoding="utf-8") as stream:
        for index in range(rows):
            row = {
                "id": f"row-{index}",
                "token_name": f"session-{index}",
                "created": "2026-01-01T00:00:00+00:00",
                **message,
            }
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            stream.write("\n")


def _measure(mode: str, source: Path, root: Path, tokenizer: Path) -> dict:
    script = textwrap.dedent(
        """
        import asyncio, json, resource, sys, time
        from pathlib import Path
        from types import MappingProxyType
        from perf_benchmark.core.models import Run
        from perf_benchmark.pipeline.hooks import HookContext, HookRegistry
        from perf_benchmark.pipeline.context import RunContext
        from perf_benchmark.pipeline.preparation.payloads import BlobStore
        from perf_benchmark.pipeline.preparation.streaming import PreparedCorpus
        from perf_benchmark.pipeline.preparation import cache as preparation_cache
        from perf_benchmark.pipeline.preparation import tool_content as tool_content_module
        from perf_benchmark.plugins import create_registry
        from perf_benchmark.runtime.cancellation import CancellationToken
        from perf_benchmark.runtime.events import EventDispatcher

        mode, source, root, tokenizer = sys.argv[1:]
        preparation_cache.cache_root = lambda: Path(root)

        class Life:
            async def start(self, stage):
                return None
            async def finish(self, *stages, outcome, **details):
                return None

        async def main():
            before = tool_content_module.conversions
            run = Run(name=mode)
            dispatcher = EventDispatcher(run, HookRegistry(), {}, HookContext(run.id, run.name, Path(root)))
            ctx = RunContext(MappingProxyType({}), Path(root), dispatcher, CancellationToken(), BlobStore())
            registry = create_registry()
            ctx.bindings = MappingProxyType({
                "loader": registry.bind("loader", "hf-datasets", {
                    "dataset": "json", "split": "train", "data_files": [source],
                    "cache_dir": str(Path(root) / "hf"), "batch_rows": 2048,
                }),
                "normalization": registry.bind("normalization", "openai-messages", {"tokenizer_path": tokenizer}),
                "selector": registry.bind("selector", "all", {}),
            })
            ctx.tool_content = mode
            corpus = PreparedCorpus(ctx.payloads)
            started = time.perf_counter()
            await corpus.prepare(run, ctx, Life())
            elapsed = time.perf_counter() - started
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            print(json.dumps({
                "elapsed": elapsed,
                "rss": rss,
                "conversions": tool_content_module.conversions - before,
                "turns": corpus.turn_count,
            }))
            await corpus.close()

        asyncio.run(main())
        """
    )
    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_DATASETS_OFFLINE"] = "1"
    completed = subprocess.run(
        [sys.executable, "-c", script, mode, str(source), str(root), str(tokenizer)],
        check=True, capture_output=True, text=True, env=env,
    )
    return json.loads(completed.stdout.strip().splitlines()[-1])


@pytest.mark.slow
def test_text_preparation_stays_within_budget(tmp_path, tokenizer_path):
    source = tmp_path / "rows.jsonl"
    _dataset(source, ROWS)
    send = _measure("send", source, tmp_path / "send", tokenizer_path)
    text = _measure("text", source, tmp_path / "text", tokenizer_path)
    assert send["turns"] == ROWS and text["turns"] == ROWS
    assert send["conversions"] == 0
    assert text["conversions"] == ROWS
    extra_time = text["elapsed"] - send["elapsed"]
    print(f"AC7b send={send} text={text} extra_time={extra_time:.3f}s")
    assert extra_time <= max(0.10 * send["elapsed"], 20)
    assert text["rss"] <= send["rss"] * 1.20


def _run_config(source, base_url, database, mode, tokenizer):
    return {
        "name": f"rate-{mode}",
        "dataset": {"tool_content": mode},
        "logging": {"level": "ERROR", "stream": "stderr"},
        "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "json", "data_files": [str(source)], "split": "train", "batch_rows": 2048,
            }},
            "normalization": {"plugin": "openai-messages", "settings": {"tokenizer_path": str(tokenizer)}},
            "selector": {"plugin": "all", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": base_url, "model": "mock", "max_tokens": 4, "stream": False, "extra_body": {},
            }},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {
                "max_concurrency": CONCURRENCY,
                "stop": {"session_count": REQUESTS},
                "on_exhausted": "error",
            }},
            "metrics": {"plugin": "standard", "settings": {"memory_limit": "256MB"}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
            "exporter": {},
        },
    }


async def _serve():
    async def complete(request):
        await request.read()
        return web.json_response({
            "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
        })

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    return server


async def _rate(tmp_path, source, mode, tokenizer, monkeypatch, index):
    monkeypatch.setattr(preparation_cache, "cache_root", lambda: tmp_path / f"cache-{mode}")
    before = tool_content_module.conversions
    server = await _serve()
    try:
        run = await Coordinator().execute(_run_config(
            source, str(server.make_url("")).rstrip("/"), tmp_path / f"{mode}-{index}.db", mode, tokenizer,
        ), base_dir=tmp_path)
    finally:
        await server.close()
    assert run.status == "succeeded", run.error
    if mode == "send":
        assert tool_content_module.conversions == before
    reader = SQLiteResultReader(tmp_path / f"{mode}-{index}.db")
    trial_id = reader.trials(run.id)[0]["trial_id"]
    point = reader.metric_points(
        run.id, scope="trial", scope_id=trial_id, window="overall", names=("workload_rps",),
    )["workload_rps"]
    assert point["availability"] == "available"
    return point["statistics"]["value"]


@pytest.mark.slow
def test_client_send_rate_text_matches_send(tmp_path, tokenizer_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    source = tmp_path / "rate.jsonl"
    _dataset(source, REQUESTS)
    send_rates, text_rates = [], []
    for index in range(3):
        send_rates.append(asyncio.run(_rate(tmp_path, source, "send", tokenizer_path, monkeypatch, index)))
        text_rates.append(asyncio.run(_rate(tmp_path, source, "text", tokenizer_path, monkeypatch, index)))
    send_median = statistics.median(send_rates)
    text_median = statistics.median(text_rates)
    delta = abs(text_median - send_median) / send_median
    record = {
        "send": send_rates, "text": text_rates,
        "send_median": send_median, "text_median": text_median, "delta": delta,
    }
    print(f"AC7c {record}")
    assert delta <= 0.03


def test_default_send_preparation_never_converts(tmp_path, tokenizer_path):
    source = tmp_path / "stable.jsonl"
    _dataset(source, 2_000)
    first = _measure("send", source, tmp_path / "a", tokenizer_path)
    second = _measure("send", source, tmp_path / "b", tokenizer_path)
    assert first["conversions"] == 0 and second["conversions"] == 0
    assert first["turns"] == 2_000 and second["turns"] == 2_000
    print(f"AC7d send prep {first['elapsed']:.3f}s rss={first['rss']} and {second['elapsed']:.3f}s rss={second['rss']}")
