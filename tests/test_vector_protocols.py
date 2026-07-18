from __future__ import annotations

import json
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.core.models import EmbeddingInput, RerankInput
from perf_benchmark.core.runtime import RequestOutcome, RequestSpec
from perf_benchmark.protocols.openai_vectors import (
    OpenAIEmbeddingClient,
    OpenAIEmbeddingEncoder,
    OpenAIEmbeddingTarget,
    OpenAIRerankEncoder,
    OpenAIRerankTarget,
    UsageOnlyJsonDecoder,
)


def _spec(model_input) -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id="request",
        attempt_id="attempt",
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=model_input,
        max_output_tokens=None,
    )


def test_embedding_encoder_accepts_only_embedding_input() -> None:
    target = OpenAIEmbeddingTarget(
        base_url="http://localhost:8000/",
        model="embed-model",
        api_key="secret",
        extra_headers={"X-Trace": "trace"},
        extra_body={"encoding_format": "float"},
    )

    request = OpenAIEmbeddingEncoder().encode(
        _spec(EmbeddingInput(("one", "two"))), target
    )

    assert request.url == "http://localhost:8000/v1/embeddings"
    assert request.headers["Authorization"] == "Bearer secret"
    assert request.headers["X-Trace"] == "trace"
    assert request.json_body == {
        "model": "embed-model",
        "input": ["one", "two"],
        "truncate_prompt_tokens": -1,
        "encoding_format": "float",
    }
    with pytest.raises(TypeError, match="EmbeddingInput"):
        OpenAIEmbeddingEncoder().encode(
            _spec(RerankInput("query", ("document",))), target
        )


def test_rerank_encoder_builds_query_and_documents() -> None:
    target = OpenAIRerankTarget(
        base_url="http://localhost:8000",
        model="rerank-model",
    )

    request = OpenAIRerankEncoder().encode(
        _spec(RerankInput("query", ("first", "second"))), target
    )

    assert request.url == "http://localhost:8000/v1/rerank"
    assert request.json_body == {
        "model": "rerank-model",
        "query": "query",
        "documents": ["first", "second"],
        "truncate_prompt_tokens": -1,
    }


@pytest.mark.parametrize(
    ("encoder", "target", "reserved"),
    [
        (
            OpenAIEmbeddingEncoder(),
            OpenAIEmbeddingTarget(
                base_url="http://localhost",
                model="m",
                extra_body={"input": "override"},
            ),
            "input",
        ),
        (
            OpenAIRerankEncoder(),
            OpenAIRerankTarget(
                base_url="http://localhost",
                model="m",
                extra_body={"query": "override"},
            ),
            "query",
        ),
    ],
)
def test_vector_encoders_reject_reserved_body_overrides(
    encoder, target, reserved
) -> None:
    model_input = (
        EmbeddingInput(("text",))
        if isinstance(encoder, OpenAIEmbeddingEncoder)
        else RerankInput("query", ("document",))
    )
    with pytest.raises(ValueError, match=reserved):
        encoder.encode(_spec(model_input), target)


def test_usage_decoder_streams_past_large_vectors_without_retaining_body() -> None:
    body = json.dumps(
        {
            "data": [{"embedding": [0.125] * 50_000}],
            "usage": {"prompt_tokens": 37, "total_tokens": 37},
        }
    ).encode()
    decoder = UsageOnlyJsonDecoder()

    for offset in range(0, len(body), 4096):
        decoder.feed(body[offset : offset + 4096])
        assert decoder.retained_bytes == 0

    assert decoder.finish().prompt_tokens == 37


@asynccontextmanager
async def _embedding_server():
    async def handler(request: web.Request):
        assert (await request.json())["input"] == ["hello"]
        return web.json_response(
            {
                "data": [{"embedding": [0.1, 0.2]}],
                "usage": {"prompt_tokens": 3, "total_tokens": 3},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/embeddings", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


class Observer:
    def __init__(self) -> None:
        self.first_outputs = []

    def on_first_output(self, offset_ns: int) -> None:
        self.first_outputs.append(offset_ns)

    def on_token(self, offset_ns: int) -> None:
        raise AssertionError("embedding responses do not produce output tokens")


@pytest.mark.asyncio
async def test_embedding_client_reuses_transport_and_records_non_stream_latency() -> None:
    async with _embedding_server() as base_url:
        client = OpenAIEmbeddingClient(
            OpenAIEmbeddingTarget(base_url=base_url, model="m"),
            timeout_s=5,
            max_connections=2,
        )
        observer = Observer()
        try:
            first = await client.execute(
                _spec(EmbeddingInput(("hello",))), observer
            )
            session = client.session
            second = await client.execute(
                _spec(EmbeddingInput(("hello",))), observer
            )
        finally:
            await client.close()

    assert first.outcome is second.outcome is RequestOutcome.SUCCESS
    assert first.prompt_tokens == second.prompt_tokens == 3
    assert first.completion_tokens == second.completion_tokens == 0
    assert first.first_output_offset_ns == first.completed_offset_ns
    assert observer.first_outputs[0] == first.completed_offset_ns
    assert session is not None
