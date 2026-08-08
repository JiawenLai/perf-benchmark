from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import (
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import (
    HttpResponseChunk,
    apply_request_middlewares,
    build_request_middlewares,
)
from perf_benchmark.protocols.http import ProtocolDecodeError
from perf_benchmark.protocols.openai_chat import (
    OpenAIChatDecoder,
    OpenAIChatEncoder,
    OpenAIChatTarget,
    ResponseCompleted,
)


def _spec() -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id="request-id",
        attempt_id="attempt",
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=ChatInput((Message("user", "hello"),)),
        max_output_tokens=8,
    )


def test_mindie_variant_propagates_request_id_header() -> None:
    target = OpenAIChatTarget(
        base_url="http://localhost", model="m", request_id_header="x-request-id"
    )
    request = apply_request_middlewares(
        OpenAIChatEncoder().encode(_spec(), target),
        _spec(),
        build_request_middlewares(target, 10),
    )

    assert request.headers["x-request-id"] == "request-id"


def test_kts_event_done_is_a_terminal_stream_marker() -> None:
    decoder = OpenAIChatDecoder(stream=True)

    events = decoder.feed(HttpResponseChunk(b"event: done\n\n", 100))

    assert events == [ResponseCompleted(100)]
    assert decoder.finish(101) == []


def test_embedded_backend_failure_rejects_stream_response() -> None:
    decoder = OpenAIChatDecoder(stream=True)

    with pytest.raises(ProtocolDecodeError, match="backend unavailable"):
        decoder.feed(
            HttpResponseChunk(
                b'data: {"status":{"code":500,"message":"backend unavailable"}}\n\n',
                100,
            )
        )


def test_embedded_backend_failure_rejects_non_stream_response() -> None:
    decoder = OpenAIChatDecoder(stream=False)
    decoder.feed(
        HttpResponseChunk(
            b'{"status":{"code":500,"message":"backend unavailable"}}',
            100,
        )
    )

    with pytest.raises(ProtocolDecodeError, match="backend unavailable"):
        decoder.finish(101)


@asynccontextmanager
async def _server(headers: list[dict[str, str]], bodies: list[dict]):
    async def handler(request: web.Request):
        headers.append(dict(request.headers))
        bodies.append(await request.json())
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/chat", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.parametrize("protocol", ["mindie", "kts", "mistral-chat", "openai-multimodal"])
@pytest.mark.asyncio
async def test_chat_variants_route_without_duplicate_clients(
    tmp_path: Path, write_jsonl, protocol: str
) -> None:
    content = (
        [
            {"type": "text", "text": "describe"},
            {
                "type": "image_url",
                "image_url": {
                    "url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"
                },
            },
        ]
        if protocol == "openai-multimodal"
        else "hello"
    )
    source = write_jsonl(
        f"{protocol}.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": content}]}],
    )
    headers: list[dict[str, str]] = []
    bodies: list[dict] = []
    result_db = tmp_path / f"{protocol}.db"
    async with _server(headers, bodies) as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": protocol, "endpoint": "/chat", "stream": False},
                ),
                dataset=DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / protocol),
                trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(
                    database=result_db,
                    reporters=(),
                ),
            )
        )

    assert result.summary.succeeded == 1
    assert ("x-request-id" in {key.lower() for key in headers[0]}) is (protocol == "mindie")
    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(connection.execute("SELECT manifest_json FROM runs").fetchone()[0])
    header_config = manifest["components"]["request_middleware"][0]["config"]
    assert (header_config["request_id_header"] == "x-request-id") is (protocol == "mindie")
    assert bodies[0]["messages"][0]["content"] == content
