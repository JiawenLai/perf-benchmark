from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    OutputConfig,
    TargetConfig,
    WarmupConfig,
)
from perf_benchmark.core.events import RequestStarted, RunPhase
from perf_benchmark.engine.events import EventPublisher


@pytest.mark.asyncio
async def test_event_publisher_can_freeze_warmup_phase() -> None:
    events = []
    publisher = EventPublisher(events.append, default_phase=RunPhase.WARMUP)

    await publisher.publish("run", "trial", RequestStarted("request"))

    assert events[0].phase is RunPhase.WARMUP


@asynccontextmanager
async def _chat_server(call_count: list[int]):
    async def handler(_request: web.Request):
        call_count[0] += 1
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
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
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_application_warmup_uses_trial_prefix_but_excludes_results(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(3)
        ],
    )
    result_db = tmp_path / "results.db"
    calls = [0]
    async with _chat_server(calls) as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                run_id="warmup-run",
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(path=source, work_dir=tmp_path / "work"),
                workload=FixedConcurrencyConfig(concurrency=2),
                warmup=WarmupConfig(
                    requests=2,
                    concurrency=1,
                    data_source="trial-prefix",
                ),
                output=OutputConfig(result_db=result_db, console=False),
            )
        )

    assert calls[0] == 5
    assert result.summary.total == result.summary.succeeded == 3
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 3
