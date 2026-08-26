"""Web and headless Run Hosts converge on one Run Control and fact path."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application.run_control import RunControlService, RunControlState
from perf_benchmark.application.run_service import (
    HeadlessRunRequest,
    HeadlessRunService,
    WebRunRequest,
    WebRunService,
)
from perf_benchmark.application.worker import RunWorkerSupervisor
from perf_benchmark.config.benchmark_definition import BenchmarkDefinition, compile_mapping


def _definition(tmp_path: Path, base_url: str, database: str) -> dict[str, object]:
    return {
        "benchmark": {
            "seed": 17,
            "fact_store": {"database": str(tmp_path / database)},
        },
        "activations": [
            {
                "name": "corpus",
                "plugin": "builtin/jsonl-dataset",
                "config": {
                    "path": str(tmp_path / "requests.jsonl"),
                    "profile": "openai-messages",
                },
            },
            {"name": "selection", "plugin": "builtin/selection"},
            {
                "name": "load",
                "plugin": "builtin/fixed-concurrency",
                "config": {
                    "concurrency": 1,
                    "measured_candidates_count": 1,
                    "warmup": {"kind": "disabled"},
                },
            },
            {
                "name": "api",
                "plugin": "builtin/openai-chat",
                "config": {
                    "base_url": base_url,
                    "model": "local-model",
                    "stream": False,
                },
            },
        ],
    }


@asynccontextmanager
async def _chat_server():
    calls = 0

    async def handler(_request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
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


def _facts(database: Path, run_id: str) -> dict[str, object]:
    with sqlite3.connect(database) as connection:
        run = connection.execute(
            "SELECT status FROM runs WHERE run_id=?", (run_id,)
        ).fetchone()
        trial = connection.execute(
            "SELECT trial_id, status FROM trials WHERE run_id=?", (run_id,)
        ).fetchone()
        attempts = connection.execute(
            "SELECT COUNT(*) FROM request_results WHERE trial_id LIKE ?",
            (f"{run_id}%",),
        ).fetchone()[0]
        samples = connection.execute(
            "SELECT DISTINCT metric FROM metric_samples WHERE trial_id=? ORDER BY metric",
            (trial[0],),
        ).fetchall()
        points = connection.execute(
            "SELECT DISTINCT metric FROM metric_points WHERE trial_id=? ORDER BY metric",
            (trial[0],),
        ).fetchall()
    return {
        "run_status": run[0],
        "trial_status": trial[1],
        "attempts": attempts,
        "sample_metrics": [row[0] for row in samples],
        "point_metrics": [row[0] for row in points],
    }


@pytest.mark.asyncio
async def test_headless_run_control_executes_and_persists_facts(tmp_path: Path) -> None:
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
    async with _chat_server() as (base_url, calls):
        config = compile_mapping(_definition(tmp_path, base_url, "headless.sqlite"))
        service = RunControlService(HeadlessRunService())
        await service.create("headless-run", HeadlessRunRequest(config, "headless-run"))
        record = await service.wait("headless-run")

    assert record.state is RunControlState.COMPLETED
    assert calls() == 1
    facts = _facts(tmp_path / "headless.sqlite", "headless-run")
    assert facts["run_status"] == facts["trial_status"] == "completed"
    assert facts["attempts"] == 1
    assert facts["sample_metrics"]


@pytest.mark.asyncio
async def test_web_and_headless_hosts_produce_equivalent_facts(tmp_path: Path) -> None:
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
    async with _chat_server() as (base_url, calls):
        headless_config = compile_mapping(_definition(tmp_path, base_url, "headless.sqlite"))
        headless_service = RunControlService(HeadlessRunService())
        await headless_service.create(
            "headless-run", HeadlessRunRequest(headless_config, "headless-run")
        )
        headless_record = await headless_service.wait("headless-run")

        definition = BenchmarkDefinition.model_validate(
            _definition(tmp_path, base_url, "web.sqlite")
        )
        config_path = tmp_path / "web.config.json"
        status_path = tmp_path / "web.status.json"
        config_path.write_text(
            json.dumps({"definition": definition.model_dump(mode="json"), "runtime": {}}),
            encoding="utf-8",
        )
        supervisor = RunWorkerSupervisor(descriptor_dir=tmp_path / "workers")
        command = (
            sys.executable,
            "-m",
            "perf_benchmark.cli.web_worker",
            "--config",
            str(config_path),
            "--status",
            str(status_path),
            "--run-id",
            "web-run",
        )
        environment = {**os.environ, "PERF_RUN_EXTRA_HEADERS_JSON": "{}"}
        web_service = RunControlService(WebRunService(supervisor))
        await web_service.create(
            "web-run",
            WebRunRequest("web-run", command, environment, status_path),
        )
        web_record = await web_service.wait("web-run")

    assert headless_record.state is RunControlState.COMPLETED
    assert web_record.state is RunControlState.COMPLETED
    assert calls() == 2
    headless_facts = _facts(tmp_path / "headless.sqlite", "headless-run")
    web_facts = _facts(tmp_path / "web.sqlite", "web-run")
    assert web_facts == headless_facts
