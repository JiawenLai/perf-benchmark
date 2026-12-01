"""Exercise the cross-tool runner with separate HTTP listeners for chat and counters."""

import json
import sys
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

from benchmarks.cross_tool_runners import ours
from perf_benchmark.app.config import load_config
from perf_benchmark.app.main import execute_config
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


async def test_runner_routes_chat_and_reads_prefix_counters(tmp_path, tokenizer_path, monkeypatch, capsys):
    proxy_requests = []
    snapshots = []

    async def chat(request):
        proxy_requests.append((request.method, request.path))
        assert (await request.json())["stream"] is True
        return web.Response(content_type="text/event-stream", text=(
            'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            '"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
            'data: [DONE]\n\n'
        ))

    async def metrics(_request):
        completed = len(proxy_requests)
        snapshots.append(completed)
        return web.Response(text=(
            f'vllm:prefix_cache_queries_total{{engine="0"}} {100 + 5 * completed}\n'
            f'vllm:prefix_cache_hits_total{{engine="0"}} {30 + 2 * completed}\n'
        ))

    proxy_app, metrics_app = web.Application(), web.Application()
    proxy_app.router.add_route("*", "/{path:.*}", chat)
    metrics_app.router.add_get("/metrics", metrics)
    output = tmp_path / "ours"
    async with TestServer(proxy_app) as proxy, TestServer(metrics_app) as prefill:
        monkeypatch.setattr(sys, "argv", [
            "ours.py", "--base-url", str(proxy.make_url("/v1")), "--tokenizer", str(tokenizer_path),
            "--output-dir", str(output), "--requests", "4", "--concurrency", "1",
            "--prefix-cache-metrics-url", str(prefill.make_url("/metrics")),
            "--aisbench-reference", "--prepare-only",
        ])
        ours.main()
        command = json.loads(capsys.readouterr().out)
        config, base_dir = load_config(Path(command[-1]))
        run = await execute_config(config, base_dir)

    assert proxy_requests == [("POST", "/v1/chat/completions")] * 4
    assert snapshots == [0, 4]
    assert run.status == "succeeded"
    reader = SQLiteResultReader(output / "results.sqlite")
    trial, = reader.trials(run.id)
    scope = {"scope": "trial", "scope_id": trial["trial_id"]}
    overall = reader.metric_points(run.id, window="overall", **scope)
    for name, expected in (("query_tokens", 20), ("hit_tokens", 8), ("hit_rate", 0.4)):
        assert overall[f"prefix_cache_{name}"]["statistics"]["value"] == expected
    for window, expected in (("aisbench_total", 4), ("aisbench_stable", 3)):
        points = reader.metric_points(run.id, window=window, **scope)
        assert points["Success Requests"]["statistics"]["value"] == expected
