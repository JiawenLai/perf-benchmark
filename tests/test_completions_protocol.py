from __future__ import annotations

from support import dataset_plugin

from support import configured_benchmark

import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.config import (
    DatasetConfig,
    DisabledWarmupPluginConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.models import CompletionInput
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import HttpResponseChunk
from perf_benchmark.plugins.protocol.openai_chat.runtime import (
    FirstOutputReceived,
    ResponseCompleted,
    TextDelta,
    UsageReceived,
)
from perf_benchmark.plugins.protocol.openai_completions.runtime import (
    OpenAICompletionDecoder,
    OpenAICompletionEncoder,
    OpenAICompletionTarget,
)


def _spec(prompt: str = "hello") -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id="request",
        attempt_id="attempt",
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=CompletionInput(prompt),
        max_output_tokens=32,
    )


def test_completion_encoder_builds_typed_prompt_payload() -> None:
    request = OpenAICompletionEncoder().encode(
        _spec(),
        OpenAICompletionTarget(
            base_url="http://localhost:8000/",
            model="m",
            api_key="secret",
            stream=True,
            extra_body={"temperature": 0.2},
        ),
    )

    assert request.url == "http://localhost:8000/v1/completions"
    assert request.json_body == {
        "model": "m",
        "prompt": "hello",
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": 32,
        "temperature": 0.2,
    }


def test_completion_decoder_handles_stream_text_and_usage() -> None:
    decoder = OpenAICompletionDecoder(stream=True)
    text = json.dumps({"choices": [{"text": "answer"}]}).encode()
    usage = json.dumps(
        {
            "choices": [],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1},
        }
    ).encode()

    events = decoder.feed(HttpResponseChunk(b"data: " + text + b"\n\n", 10))
    events += decoder.feed(HttpResponseChunk(b"data: " + usage + b"\n\n", 20))
    events += decoder.feed(HttpResponseChunk(b"data: [DONE]\n\n", 30))

    assert events == [
        FirstOutputReceived(10),
        TextDelta("answer", 10),
        UsageReceived(2, 1, 0, 20),
        ResponseCompleted(30),
    ]


@asynccontextmanager
async def _completion_server(prompts: list[str]):
    async def handler(request: web.Request):
        body = await request.json()
        prompts.append(body["prompt"])
        return web.json_response(
            {
                "choices": [{"text": "ok"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/completions", handler)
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
async def test_completions_run_through_typed_application(tmp_path: Path, write_jsonl) -> None:
    source = write_jsonl(
        "completions.jsonl",
        [
            {"id": "one", "prompt": "first"},
            {"id": "two", "prompt": "second"},
        ],
    )
    prompts: list[str] = []
    async with _completion_server(prompts) as base_url:
        result = await run_benchmark(
            configured_benchmark(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={
                        "kind": "openai-completions",
                        "endpoint": "/v1/completions",
                        "stream": False,
                    },
                ),
                dataset=dataset_plugin('openai-completions-dataset', 
                    path=source,
                                        work_dir=tmp_path / "work",
                ),
                trials=ClosedLoopTrialsConfig(measured_candidates_count=2, concurrencies=2),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(
                    database=tmp_path / "results.db",
                    reporters=(),
                ),
            )
        )

    assert result.summary.offered == result.summary.succeeded == 2
    assert sorted(prompts) == ["first", "second"]
