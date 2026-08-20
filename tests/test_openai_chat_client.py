from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestOutcome, RequestSpec
from perf_benchmark.protocols.api_keys import RoundRobinApiKeySelector
from perf_benchmark.protocols.http import build_request_middlewares
from perf_benchmark.protocols.openai_chat import OpenAIChatClient, OpenAIChatTarget


def _spec(
    *,
    scheduled_offset_ns: int = 0,
    monotonic_origin_ns: int | None = None,
    request_id: str = "request",
    attempt_id: str = "attempt",
) -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id=request_id,
        attempt_id=attempt_id,
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=ChatInput(messages=(Message("user", "hello"),)),
        max_output_tokens=8,
        scheduled_offset_ns=scheduled_offset_ns,
        monotonic_origin_ns=monotonic_origin_ns,
    )


class RecordingObserver:
    def __init__(self) -> None:
        self.first: list[int] = []
        self.tokens: list[int] = []

    def on_first_output(self, offset_ns: int) -> None:
        self.first.append(offset_ns)

    def on_token(self, offset_ns: int) -> None:
        self.tokens.append(offset_ns)


@asynccontextmanager
async def _server(handler):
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
async def test_streaming_client_collects_text_usage_and_timings() -> None:
    received = []

    async def handler(request: web.Request):
        received.append(await request.json())
        response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"hel"}}]}\n\n')
        await asyncio.sleep(0.001)
        await response.write(b'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n')
        await response.write(
            b'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":2,'
            b'"prompt_tokens_details":{"cached_tokens":1}}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        await response.write_eof()
        return response

    observer = RecordingObserver()
    async with _server(handler) as base_url:
        client = OpenAIChatClient(
            OpenAIChatTarget(base_url=base_url, model="m", api_key="key"),
            timeout_s=1,
        )
        result = await client.execute(_spec(), observer)
        await client.close()

    assert result.outcome is RequestOutcome.SUCCESS
    assert result.generated_text == "hello"
    assert (result.prompt_tokens, result.completion_tokens, result.cached_tokens) == (4, 2, 1)
    assert result.started_offset_ns <= result.first_output_offset_ns <= result.completed_offset_ns
    assert observer.first == [result.first_output_offset_ns]
    assert observer.tokens == list(result.token_offsets_ns)
    assert received[0]["stream"] is True


@pytest.mark.asyncio
async def test_api_key_slot_diagnostics_count_only_transport_send_attempts() -> None:
    calls = 0

    async def handler(_request: web.Request):
        nonlocal calls
        calls += 1
        if calls == 2:
            return web.Response(status=429, reason="rate limited")
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    selector = RoundRobinApiKeySelector(("slot-zero-secret", "slot-one-secret"))
    async with _server(handler) as base_url:
        target = OpenAIChatTarget(base_url=base_url, model="m", stream=False)
        client = OpenAIChatClient(
            target,
            timeout_s=1,
            middlewares=build_request_middlewares(
                target, 1, api_key_selector=selector
            ),
        )
        first = await client.execute(_spec(request_id="first"), RecordingObserver())
        failed = await client.execute(_spec(request_id="retry-me"), RecordingObserver())
        retry = await client.execute(
            _spec(request_id="retry-me", attempt_id="attempt-2"), RecordingObserver()
        )
        client._prepare_request(
            client.encoder.encode(_spec(request_id="never-sent"), target),
            _spec(request_id="never-sent"),
        )
        diagnostics = client.connector_diagnostics()
        await client.close()

    assert first.outcome is RequestOutcome.SUCCESS
    assert failed.outcome is RequestOutcome.HTTP_ERROR
    assert retry.outcome is RequestOutcome.SUCCESS
    assert diagnostics["api_key_slots"] == {"0": 1, "1": 2}
    serialized = repr(diagnostics)
    assert "slot-zero-secret" not in serialized
    assert "slot-one-secret" not in serialized


@pytest.mark.asyncio
async def test_no_key_requests_do_not_emit_api_key_slot_diagnostics() -> None:
    async def handler(_request: web.Request):
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    async with _server(handler) as base_url:
        client = OpenAIChatClient(
            OpenAIChatTarget(base_url=base_url, model="m", stream=False), timeout_s=1
        )
        await client.execute(_spec(), RecordingObserver())
        diagnostics = client.connector_diagnostics()
        await client.close()

    assert "api_key_slots" not in diagnostics


@pytest.mark.asyncio
async def test_client_preserves_openai_message_tool_fields() -> None:
    received = []

    async def handler(request: web.Request):
        received.append(await request.json())
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    spec = RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id="request",
        attempt_id="attempt",
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=ChatInput(
            messages=(
                Message(
                    "assistant",
                    "",
                    {"tool_calls": [{"id": "call-1", "type": "function"}]},
                ),
                Message("tool", "result", {"tool_call_id": "call-1"}),
            ),
            tools=({"type": "function", "function": {"name": "lookup"}},),
        ),
        max_output_tokens=1,
    )
    async with _server(handler) as base_url:
        client = OpenAIChatClient(
            OpenAIChatTarget(base_url=base_url, model="m", stream=False), timeout_s=1
        )
        result = await client.execute(spec, RecordingObserver())
        await client.close()

    assert result.outcome is RequestOutcome.SUCCESS
    assert received[0]["messages"] == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "call-1", "type": "function"}],
        },
        {"role": "tool", "content": "result", "tool_call_id": "call-1"},
    ]


@pytest.mark.asyncio
async def test_non_streaming_client() -> None:
    async def handler(_request: web.Request):
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "answer"}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1},
            }
        )

    async with _server(handler) as base_url:
        client = OpenAIChatClient(
            OpenAIChatTarget(base_url=base_url, model="m", stream=False),
            timeout_s=1,
        )
        result = await client.execute(_spec(), RecordingObserver())
        await client.close()

    assert result.outcome is RequestOutcome.SUCCESS
    assert result.generated_text == "answer"
    assert result.first_output_offset_ns is not None


@pytest.mark.asyncio
async def test_client_preserves_scheduler_time_and_uses_trial_monotonic_origin() -> None:
    async def handler(_request: web.Request):
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    ticks = iter(range(1_000, 10_000, 100))
    async with _server(handler) as base_url:
        client = OpenAIChatClient(
            OpenAIChatTarget(base_url=base_url, model="m", stream=False),
            monotonic_ns=lambda: next(ticks),
        )
        result = await client.execute(
            _spec(scheduled_offset_ns=50, monotonic_origin_ns=900), RecordingObserver()
        )
        await client.close()

    assert result.scheduled_offset_ns == 50
    assert result.started_offset_ns == 200
    assert result.completed_offset_ns >= result.started_offset_ns


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 503])
async def test_http_error_is_classified_without_raising(status: int) -> None:
    async def handler(_request: web.Request):
        return web.json_response({"error": {"message": "busy"}}, status=status)

    async with _server(handler) as base_url:
        client = OpenAIChatClient(OpenAIChatTarget(base_url=base_url, model="m"))
        result = await client.execute(_spec(), RecordingObserver())
        await client.close()

    assert result.outcome is RequestOutcome.HTTP_ERROR
    assert result.http_status == status
    assert result.error_code == f"http_{status}"
    assert "busy" not in result.error_message
    assert "response body redacted" in result.error_message


@pytest.mark.asyncio
async def test_timeout_is_classified_without_leaking_session() -> None:
    async def handler(_request: web.Request):
        await asyncio.sleep(0.1)
        return web.json_response({"choices": []})

    async with _server(handler) as base_url:
        client = OpenAIChatClient(OpenAIChatTarget(base_url=base_url, model="m"), timeout_s=0.01)
        result = await client.execute(_spec(), RecordingObserver())
        await client.close()

    assert result.outcome is RequestOutcome.TIMEOUT
    assert result.error_code == "timeout"


@pytest.mark.asyncio
async def test_cancellation_propagates_and_releases_response() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def handler(_request: web.Request):
        started.set()
        await release.wait()
        return web.json_response({"choices": []})

    async with _server(handler) as base_url:
        client = OpenAIChatClient(OpenAIChatTarget(base_url=base_url, model="m"))
        task = asyncio.create_task(client.execute(_spec(), RecordingObserver()))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        await client.close()
        assert client.session.closed


@pytest.mark.asyncio
async def test_client_reuses_one_aiohttp_session() -> None:
    async def handler(_request: web.Request):
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    async with _server(handler) as base_url:
        client = OpenAIChatClient(OpenAIChatTarget(base_url=base_url, model="m", stream=False))
        await client.execute(_spec(), RecordingObserver())
        first_session = client.session
        await client.execute(_spec(), RecordingObserver())
        assert client.session is first_session
        await client.close()
        assert first_session.closed
