from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.config.benchmark_definition import compile_mapping


@asynccontextmanager
async def _slow_then_fast_chat_server():
    calls = 0

    async def handler(_request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.sleep(2)
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", lambda: calls
    finally:
        await runner.cleanup()


def _definition(tmp_path: Path, base_url: str) -> dict[str, object]:
    return {
        "benchmark": {
            "seed": 53,
            "fact_store": {"database": str(tmp_path / "cancel-definition.sqlite")},
        },
        "activations": [
            {
                "name": "corpus",
                "plugin": "openai-messages-dataset",
                "config": {"path": str(tmp_path / "requests.jsonl")},
            },
            {"name": "selection", "plugin": "selection"},
            {
                "name": "load",
                "plugin": "fixed-concurrency",
                "config": {
                    "concurrency": 1,
                    "measured_candidates_count": 1,
                    "warmup": {"kind": "disabled"},
                    "cancel": {
                        "time": {"distribution": "constant", "value": "50ms"},
                    },
                    "retry": {
                        "max_retries": 1,
                        "reasons": ["response-stream-policy"],
                        "backoff": {"distribution": "constant", "value": "1ms"},
                    },
                },
            },
            {
                "name": "api",
                "plugin": "openai-chat",
                "config": {
                    "base_url": base_url,
                    "model": "local-model",
                    "stream": False,
                },
            },
        ],
    }


@pytest.mark.asyncio
async def test_definition_path_non_streaming_time_cancel_retries(
    tmp_path: Path,
) -> None:
    (tmp_path / "requests.jsonl").write_text(
        json.dumps(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "token_name": "user-1",
                "created": "2026-08-20T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    async with _slow_then_fast_chat_server() as (base_url, calls):
        result = await run_benchmark(
            compile_mapping(_definition(tmp_path, base_url)),
            run_id="cancel-definition-run",
        )

    assert calls() >= 2
    assert result.summary.offered == result.summary.succeeded == 1
    with sqlite3.connect(result.result_db) as connection:
        attempts = connection.execute(
            "SELECT attempt_id, outcome, error_code, cancellation_trigger, "
            "retry_of_attempt_id FROM request_results "
            "WHERE trial_id LIKE 'cancel-definition-run%' ORDER BY started_ns, attempt_id"
        ).fetchall()
        logical = connection.execute(
            "SELECT outcome, attempt_count, retry_count FROM logical_requests"
        ).fetchone()
        provenance = json.loads(
            connection.execute(
                "SELECT provenance_json FROM runs WHERE run_id='cancel-definition-run'"
            ).fetchone()[0]
        )

    assert len(attempts) == 2
    cancelled = next(row for row in attempts if row[1] == "cancelled")
    succeeded = next(row for row in attempts if row[1] == "success")
    assert cancelled[2] == "response-stream-policy"
    assert cancelled[3] == "time"
    assert cancelled[4] is None
    assert succeeded[4] == cancelled[0]
    assert logical == ("success", 2, 1)
    assert provenance["cancellation_policy"]["time"]["value"] == 50_000_000
    assert provenance["retry_policy"]["reasons"] == ["response-stream-policy"]
