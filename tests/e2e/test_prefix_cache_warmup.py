"""Mock vLLM: warmup moves prefix-cache counters, official results stay on the measured window."""

import json
import sqlite3
from time import perf_counter_ns

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.app.main import execute_config
from perf_benchmark.app.results import create_app
from perf_benchmark.corpus.prefix_cache import (
    prefix_cache_counter_delta,
    prefix_cache_counter_window,
)
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

PROMPT_TOKENS = 5
HIT_TOKENS = 2
FORMAL_TURNS = 2


def _exposition(queries, hits):
    return (
        "# TYPE vllm:prefix_cache_hits_total counter\n"
        f'vllm:prefix_cache_hits_total{{engine="0",model_name="mock"}} {hits}\n'
        "# TYPE vllm:prefix_cache_queries_total counter\n"
        f'vllm:prefix_cache_queries_total{{engine="0",model_name="mock"}} {queries}\n'
    )


def _record(samples, queries, hits):
    samples.append((perf_counter_ns(), _exposition(queries, hits)))


async def _mock_vllm(samples):
    counters = {"queries": 0, "hits": 0}
    seen = []

    async def metrics(_request):
        return web.Response(text=_exposition(counters["queries"], counters["hits"]))

    async def models(_request):
        return web.json_response({"data": [{"id": "mock"}]})

    async def complete(request):
        seen.append(await request.json())
        counters["queries"] += PROMPT_TOKENS
        counters["hits"] += HIT_TOKENS
        _record(samples, counters["queries"], counters["hits"])
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')
        await response.write(
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_get("/metrics", metrics)
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    return server, seen


def _dataset(path):
    rows = [
        {
            "id": f"request-{index}",
            "token_name": "session",
            "created": "2026-09-04T00:00:00Z",
            "messages": [{"role": "user", "content": f"prompt {index}"}],
            "usage": {"prompt_tokens": PROMPT_TOKENS, "completion_tokens": 2},
        }
        for index in range(FORMAL_TURNS)
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _config(source, base_url, database, warmup_requests):
    config = {
        "name": "prefix-cache-window",
        "logging": {"level": "WARNING", "stream": "stderr"},
        "pipeline": {
            "loader": {
                "plugin": "hf-datasets",
                "settings": {
                    "dataset": "json",
                    "data_files": [str(source)],
                    "split": "train",
                    "batch_rows": 8,
                },
            },
            "normalization": {"plugin": "openai-messages", "settings": {}},
            "selector": {
                "plugin": "token-length",
                "settings": {"input_tokens_gt": 0, "output_tokens_lt": 1000, "limit": FORMAL_TURNS},
            },
            "executor": {
                "plugin": "openai-chat",
                "settings": {
                    "base_url": base_url,
                    "model": "mock",
                    "max_tokens": 3,
                    "extra_body": {},
                },
            },
            "scheduler": {
                "plugin": "single-turn-closed-loop",
                "settings": {
                    "max_concurrency": 1,
                    "stop": {"session_count": FORMAL_TURNS},
                    "on_exhausted": "error",
                },
            },
            "metrics": {"plugin": "standard", "settings": {"memory_limit": "64MB"}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
            "exporter": {},
        },
    }
    if warmup_requests is not None:
        config["pipeline"]["executor"]["settings"]["cache_salt_enabled"] = True
        config["application"] = {
            "preparation": {
                "adapter": "vllm",
                "exclusive": True,
                "warmup_requests": warmup_requests,
            },
        }
    return config


def _measured_start(database):
    with sqlite3.connect(database) as connection:
        value = connection.execute("SELECT MIN(start_ns) FROM turns").fetchone()[0]
    assert value is not None
    return value


async def _runs_view(root, run_id):
    async with TestClient(TestServer(create_app(root))) as client:
        listed = await (await client.get("/api/runs")).json()
        detail = await (await client.get(f"/api/runs/{run_id}")).json()
        requests = await (await client.get(f"/api/runs/{run_id}/requests")).json()
        metrics = await (await client.get(f"/api/runs/{run_id}/metrics")).json()
    return listed, detail, requests, metrics


async def test_explicit_zero_warmup_requests_matches_tip(tmp_path):
    """warmup_requests: 0 matches tip 41bdf865: reject it, send no traffic, leave counters at 0."""
    root = tmp_path / "zero"
    root.mkdir()
    source, database = root / "prompts.jsonl", root / "run.sqlite"
    _dataset(source)
    samples = []
    server, seen = await _mock_vllm(samples)
    _record(samples, 0, 0)
    try:
        config = _config(source, str(server.make_url("")).rstrip("/"), database, 0)
        with pytest.raises(ValueError, match="warmup_requests must be a positive integer"):
            await execute_config(config, root)
    finally:
        await server.close()
    assert seen == []
    assert samples == [(samples[0][0], _exposition(0, 0))]
    assert not database.exists()


@pytest.mark.parametrize("warmup_requests", [2, None])
async def test_mock_vllm_query_tokens_follow_measured_requests(tmp_path, warmup_requests):
    label = "warmup" if warmup_requests else "plain"
    await _assert_measured_window(tmp_path / label, warmup_requests)


async def _assert_measured_window(root, warmup_requests):
    root.mkdir()
    source, database = root / "prompts.jsonl", root / "run.sqlite"
    _dataset(source)
    samples = []
    server, seen = await _mock_vllm(samples)
    _record(samples, 0, 0)
    try:
        config = _config(source, str(server.make_url("")).rstrip("/"), database, warmup_requests)
        run = await execute_config(config, root)
    finally:
        await server.close()

    measured_queries = PROMPT_TOKENS * FORMAL_TURNS
    measured_hits = HIT_TOKENS * FORMAL_TURNS
    assert run.status == "succeeded"
    assert len(seen) == FORMAL_TURNS + (warmup_requests or 0)
    reader = SQLiteResultReader(database)
    turns = tuple(reader.iter_turn_records(run.id))
    assert len(turns) == FORMAL_TURNS
    assert sum(turn["usage"]["prompt_tokens"] for turn in turns) == measured_queries
    assert all("warmup" not in turn["turn_id"] for turn in turns)
    if warmup_requests:
        preparation = reader.trials(run.id)[0]["metadata"]["preparation"]
        assert (preparation["planned_requests"], preparation["succeeded_requests"]) == (2, 2)

    listed, detail, requests, metrics = await _runs_view(root, run.id)
    assert [item["id"] for item in listed["items"]] == [run.id]
    assert detail["items"][0]["succeeded_turns"] == FORMAL_TURNS
    assert requests["total"] == FORMAL_TURNS
    assert sum(item["input_tokens"] for item in requests["items"]) == measured_queries
    prompt_totals = [
        item["value"]
        for item in metrics["items"]
        if item["metric"] == "total_prompt_tokens" and item["statistic"] == "value"
    ]
    assert prompt_totals and set(prompt_totals) == {measured_queries}

    measured_start = _measured_start(database)
    window = prefix_cache_counter_window(samples, measured_start)
    whole_run = prefix_cache_counter_delta(samples[0][1], samples[-1][1])
    assert window["query_tokens"] == measured_queries
    assert window["hit_tokens"] == measured_hits
    assert window["hit_rate"] == measured_hits / measured_queries
    if warmup_requests:
        assert whole_run["query_tokens"] == measured_queries + PROMPT_TOKENS * warmup_requests
        assert window["query_tokens"] != whole_run["query_tokens"]
    else:
        assert window == whole_run
