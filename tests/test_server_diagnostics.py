from __future__ import annotations

from support import dataset_plugin

from support import configured_benchmark

import json
import logging
import sqlite3
from contextlib import asynccontextmanager

import pytest
from aiohttp import web
from pydantic import ValidationError

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.application.observability.server_diagnostics import (
    configured_target_diagnostics_bindings,
)
from perf_benchmark.config import (
    DatasetConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)


@asynccontextmanager
async def _service(*, metric_status=200, metric_type="text/plain", reset=False):
    state = {"requests": 0, "metric_reads": 0, "headers": []}

    async def models(_request):
        return web.json_response({"data": [{"id": "model"}]})

    async def chat(_request):
        state["requests"] += 1
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    async def metrics(request):
        state["metric_reads"] += 1
        state["headers"].append(dict(request.headers))
        value = 0 if reset and state["metric_reads"] >= 3 else state["requests"] + 5
        return web.Response(
            text=f"# TYPE requests counter\nrequests_total {value}\n",
            status=metric_status,
            content_type=metric_type,
        )

    app = web.Application()
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_get("/metrics", metrics)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        yield f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}", state
    finally:
        await runner.cleanup()


def _target(base_url: str, **diagnostics) -> TargetConfig:
    return TargetConfig(
        base_url=base_url,
        model="model",
        protocol={"kind": "openai-chat", "stream": False},
        extra_headers={"X-Cluster": "test"},
        server_diagnostics=(
            {
                "kind": "prometheus-counters",
                "metric_names": ("requests_total",),
                **diagnostics,
            },
        ),
    )


@pytest.mark.asyncio
async def test_prometheus_probe_requires_http_and_media_contract(caplog) -> None:
    async with _service(metric_status=404) as (base_url, _state):
        collector = configured_target_diagnostics_bindings(_target(base_url))[
            0
        ].provider.with_api_key("secret")
        with caplog.at_level(logging.WARNING):
            result = await collector.probe()
    assert result["status"] == "unavailable"
    assert result["reason"] == "http_404"
    assert "secret" not in caplog.text
    assert await collector.capture() is None

    async with _service(metric_type="application/json") as (base_url, _state):
        collector = configured_target_diagnostics_bindings(_target(base_url))[
            0
        ].provider.with_api_key("secret")
        assert (await collector.probe())["status"] == "unavailable"


@pytest.mark.asyncio
async def test_prometheus_probe_strict_mode_fails_explicitly() -> None:
    async with _service(metric_status=405) as (base_url, _state):
        collector = configured_target_diagnostics_bindings(
            _target(base_url, on_unavailable="error")
        )[0].provider.with_api_key("secret")
        with pytest.raises(ValueError, match="server diagnostics unavailable"):
            await collector.probe()


def test_prometheus_probe_path_cannot_contain_query_or_fragment() -> None:
    with pytest.raises(ValidationError):
        _target("http://localhost", path="/metrics?token=secret")


@pytest.mark.asyncio
async def test_trial_persists_exact_counter_delta_and_hashes(
    tmp_path, write_jsonl, caplog, monkeypatch
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    result_db = tmp_path / "results.db"
    monkeypatch.setenv("PERF_TARGET_API_KEY", "secret")
    async with _service() as (base_url, state):
        with caplog.at_level(logging.DEBUG):
            await run_benchmark(
                configured_benchmark(
                    target=_target(base_url),
                    dataset=dataset_plugin('openai-messages-dataset', 
                        path=source,
                                                work_dir=tmp_path / "work",
                    ),
                    trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
                    warmup={"kind": "disabled"},
                    results=ResultsConfig(database=result_db, reporters=()),
                )
            )

    with sqlite3.connect(result_db) as connection:
        run_diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM runs").fetchone()[0]
        )
        diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM trials").fetchone()[0]
        )["server_diagnostics"]["prometheus-counters"]
    assert run_diagnostics["plugins"]["prometheus-counters"]["status"] == "available"
    assert diagnostics["status"] == "ok"
    assert diagnostics["metrics"]["requests_total"]["delta"] == 1
    assert len(diagnostics["before_hash"]) == len(diagnostics["after_hash"]) == 64
    assert state["metric_reads"] == 3
    assert all(item["Authorization"] == "Bearer secret" for item in state["headers"])
    assert all(item["X-Cluster"] == "test" for item in state["headers"])
    assert "secret" not in caplog.text
    assert "secret" not in json.dumps(run_diagnostics)
    assert "secret" not in json.dumps(diagnostics)


@pytest.mark.asyncio
async def test_trial_marks_counter_reset_unavailable(tmp_path, write_jsonl, monkeypatch) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    result_db = tmp_path / "results.db"
    monkeypatch.setenv("PERF_TARGET_API_KEY", "secret")
    async with _service(reset=True) as (base_url, _state):
        await run_benchmark(
            configured_benchmark(
                target=_target(base_url),
                dataset=dataset_plugin('openai-messages-dataset', 
                    path=source,
                                        work_dir=tmp_path / "work",
                ),
                trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
                warmup={"kind": "disabled"},
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )
    with sqlite3.connect(result_db) as connection:
        diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM trials").fetchone()[0]
        )["server_diagnostics"]["prometheus-counters"]
    assert diagnostics == {
        "endpoint": "/metrics",
        "parser_version": "prometheus-text-v1",
        "reason": "counter_reset",
        "status": "unavailable",
    }
