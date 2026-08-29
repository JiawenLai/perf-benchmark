from __future__ import annotations

from support import configured_effective_config

from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.application.composition.assembly import build_plugin_graph
from perf_benchmark.config import (
    DatasetConfig,
    DisabledWarmupPluginConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding


@asynccontextmanager
async def _vector_server(captured: list[tuple[str, dict]]):
    async def embeddings(request: web.Request):
        body = await request.json()
        captured.append(("embeddings", body))
        return web.json_response(
            {
                "data": [{"embedding": [0.1, 0.2]}],
                "usage": {"prompt_tokens": 4, "total_tokens": 4},
            }
        )

    async def rerank(request: web.Request):
        body = await request.json()
        captured.append(("rerank", body))
        return web.json_response(
            {
                "results": [{"index": 0, "relevance_score": 0.9}],
                "usage": {"prompt_tokens": 7, "total_tokens": 7},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/embeddings", embeddings)
    app.router.add_post("/v1/rerank", rerank)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.parametrize(
    ("protocol", "adapter", "endpoint", "rows", "expected"),
    [
        (
            "openai-embeddings",
            "openai-embeddings",
            "/v1/embeddings",
            [
                {"id": "e1", "input": ["one", "two"]},
                {"id": "e2", "input": "three"},
            ],
            ("embeddings", "input", ["one", "two"]),
        ),
        (
            "openai-rerank",
            "openai-rerank",
            "/v1/rerank",
            [
                {"id": "r1", "query": "q1", "documents": ["a", "b"]},
                {"id": "r2", "query": "q2", "documents": ["c"]},
            ],
            ("rerank", "query", "q1"),
        ),
    ],
)
@pytest.mark.asyncio
async def test_vector_protocols_run_through_application(
    tmp_path: Path,
    write_jsonl,
    protocol: str,
    adapter: str,
    endpoint: str,
    rows: list[dict],
    expected: tuple,
) -> None:
    source = write_jsonl(f"{adapter}.jsonl", rows)
    captured: list[tuple[str, dict]] = []
    async with _vector_server(captured) as base_url:
        result = await run_benchmark(
            configured_effective_config(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": protocol, "endpoint": endpoint, "stream": False},
                ),
                    dataset=DatasetConfig(
                        path=source,
                        profile=adapter,
                    work_dir=tmp_path / "work" / adapter,
                ),
                trials=ClosedLoopTrialsConfig(measured_candidates_count=2, concurrencies=2),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(
                    database=tmp_path / f"{adapter}.db",
                    reporters=(),
                ),
            )
        )

    assert result.summary.offered == result.summary.succeeded == 2
    assert result.summary.mean_output_tokens == 0
    assert {kind for kind, _body in captured} == {expected[0]}
    assert expected[2] in [body[expected[1]] for _kind, body in captured]


def test_source_route_and_protocol_must_match(tmp_path: Path, write_jsonl) -> None:
    config = configured_effective_config(
        target=TargetConfig(
            base_url="http://localhost",
            model="m",
            protocol={
                "kind": "openai-embeddings",
                "endpoint": "/v1/embeddings",
                "stream": False,
            },
        ),
        dataset=DatasetConfig(
            path=write_jsonl("data.jsonl", []),
            profile="openai-messages",
            work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    with pytest.raises(ValueError, match="canonical input kind 'chat'"):
        build_plugin_graph(
            config,
            profile_binding=resolve_profile_binding(
                config.dataset.profile, config.dataset.profile_settings
            ),
            input_kind=CanonicalInputKind.CHAT,
        )
