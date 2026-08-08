from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.application.preparation_execution import PreparationFailed
from perf_benchmark.application.preparation_execution import PreparationExecutionStore
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.protocols.discovery import preflight_model
from perf_benchmark.application.server_diagnostics import configured_server_diagnostics_bindings


@asynccontextmanager
async def _server(models, *, status: int = 200, requests: list | None = None):
    async def list_models(request: web.Request):
        if requests is not None:
            requests.append((request.path, dict(request.headers)))
        return web.json_response(models, status=status)

    async def chat(request: web.Request):
        body = await request.json()
        if requests is not None:
            requests.append((request.path, body))
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    async def metrics(_request: web.Request):
        return web.Response(
            text="# TYPE requests_total counter\nrequests_total 1\n",
            content_type="text/plain",
        )

    app = web.Application()
    app.router.add_get("/v1/models", list_models)
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_get("/metrics", metrics)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        yield f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_missing_model_selects_first_and_forwards_discovery_headers(caplog) -> None:
    requests = []
    async with _server(
        {"data": [{"id": "model-a"}, {"id": "model-b"}]}, requests=requests
    ) as base_url:
        with caplog.at_level(logging.DEBUG):
            model = await preflight_model(base_url, "", "secret", {"X-Cluster": "test"}, 5)

    assert model == "model-a"
    assert requests[0][0] == "/v1/models"
    assert requests[0][1]["Authorization"] == "Bearer secret"
    assert requests[0][1]["X-Cluster"] == "test"
    assert "multiple_models_discovered selected=model-a count=2" in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.asyncio
async def test_configured_model_allows_service_without_discovery_endpoint() -> None:
    async with _server({}, status=404) as base_url:
        assert await preflight_model(base_url, "configured", "", {}, 5) == "configured"

    async with _server({"data": []}) as base_url:
        assert await preflight_model(base_url, "configured", "", {}, 5) == "configured"


@pytest.mark.asyncio
async def test_missing_model_rejects_empty_discovery_response() -> None:
    async with _server({"data": []}) as base_url:
        with pytest.raises(ValueError, match="returned no model IDs"):
            await preflight_model(base_url, "", "", {}, 5)


@pytest.mark.asyncio
async def test_server_diagnostics_probe_rejects_unavailable_endpoint_without_guessing() -> None:
    async with _server({"data": []}) as base_url:
        target = TargetConfig(
            base_url=base_url,
            server_diagnostics=(
                {"kind": "prometheus-counters", "path": "/profile", "metric_names": ("requests_total",)},
            ),
        )
        binding = configured_server_diagnostics_bindings(target)[0]
        result = await binding.factory.probe()
    assert result["status"] == "unavailable"
    assert result["reason"] == "http_404"


@pytest.mark.asyncio
async def test_server_diagnostics_probe_validates_prometheus_content_type() -> None:
    async with _server({"data": []}) as base_url:
        target = TargetConfig(
            base_url=base_url,
            server_diagnostics=(
                {"kind": "prometheus-counters", "metric_names": ("requests_total",)},
            ),
        )
        binding = configured_server_diagnostics_bindings(target)[0]
        result = await binding.factory.probe()
    assert result["status"] == "available"
    assert result["content_type"] == "text/plain"


@pytest.mark.asyncio
async def test_preflight_failure_happens_after_exact_prepare_and_allocation(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "request.jsonl",
        [{
            "id": "one",
            "token_name": "user-1",
            "created": "2026-08-07T00:00:00Z",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "messages": [{"role": "user", "content": "hello"}],
        }],
    )
    work_dir = tmp_path / "work"
    sentinel = tmp_path / "unrelated.txt"
    sentinel.write_text("keep", encoding="utf-8")

    async def unavailable(*_args, **_kwargs):
        assert tuple((tmp_path / "selections").glob("*.db"))
        raise ValueError("service unavailable")

    monkeypatch.setattr("perf_benchmark.application.preflight_model", unavailable)
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://unavailable.invalid"),
        dataset=DatasetConfig(path=source, profile="openai-messages", work_dir=work_dir),
        selection={"measured_count": 1},
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        warmup={"kind": "disabled"},
        results=ResultsConfig(database=tmp_path / "result.db", reporters=()),
    )

    with pytest.raises(PreparationFailed, match="workload preparation failed") as caught:
        await run_benchmark(config)

    assert caught.value.__cause__ is None
    failed = PreparationExecutionStore(work_dir / "preparation-executions.db").all()[0]
    assert failed.error_type == "ValueError"
    assert sentinel.read_text(encoding="utf-8") == "keep"
    assert not config.results.database.exists()


@pytest.mark.asyncio
async def test_fixed_supply_failure_makes_zero_target_or_diagnostics_calls(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "insufficient.jsonl",
        [{
            "id": "one",
            "token_name": "user-1",
            "created": "2026-08-07T00:00:00Z",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "messages": [{"role": "user", "content": "hello"}],
        }],
    )
    calls = []

    async def unexpected(*_args, **_kwargs):
        calls.append("network")
        raise AssertionError("network preflight must follow exact allocation")

    monkeypatch.setattr("perf_benchmark.application.preflight_model", unexpected)
    monkeypatch.setattr("perf_benchmark.application._probe_server_diagnostics", unexpected)
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://unused", model="m"),
        dataset=DatasetConfig(
            path=source, profile="openai-messages", work_dir=tmp_path / "work"
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=2),
        results=ResultsConfig(database=tmp_path / "result.db", reporters=()),
    )

    with pytest.raises(PreparationFailed, match="workload preparation failed") as caught:
        await run_benchmark(config)
    assert caught.value.__cause__ is None
    assert calls == []
    assert not config.results.database.exists()


@pytest.mark.asyncio
async def test_discovered_model_is_frozen_into_requests_and_run_manifest(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "request.jsonl",
        [{
            "id": "one",
            "token_name": "user-1",
            "created": "2026-08-07T00:00:00Z",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "messages": [{"role": "user", "content": "hello"}],
        }],
    )
    result_db = tmp_path / "result.db"
    requests = []
    async with _server({"data": [{"id": "discovered"}]}, requests=requests) as base_url:
        await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "work"),
                trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
                warmup={"kind": "disabled"},
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    assert requests[1][1]["model"] == "discovered"
    with sqlite3.connect(result_db) as connection:
        effective, manifest = connection.execute(
            "SELECT effective_config_json,manifest_json FROM runs"
        ).fetchone()
    assert json.loads(effective)["target"]["model"] == "discovered"
    assert json.loads(manifest)["target_model"] == "discovered"
