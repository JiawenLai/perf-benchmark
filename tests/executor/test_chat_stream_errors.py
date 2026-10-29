"""HTTP 200 Chat SSE in-band errors stay failed.

EvalScope #1887 / v1.14: ``{"error": ...}`` (non-null) and flat
``{"object": "error", ...}`` under HTTP 200 are failed requests. They do not
enter success, goodput, or completion-token / TTFT success totals. A completed
stream still succeeds. HTTP 4xx/5xx stays a service failure.
"""

import json

from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark import _native
from perf_benchmark.plugins.metrics.standard.goodput import score_recorded
from tests.runtime.native_support import request as _request


_ERROR = {
    "error": {
        "message": "engine failed",
        "type": "InternalServerError",
        "param": None,
        "code": 500,
    }
}
_FLAT_ERROR = {
    "object": "error",
    "message": "engine failed",
    "type": "InternalServerError",
    "code": 500,
}
_DONE = b"data: [DONE]\n\n"
_SLO = {"ttft": 1_000_000.0, "e2el": 1_000_000.0}


def _sse(payload):
    return f"data: {json.dumps(payload)}\n\n".encode()


def _chunk(text):
    return _sse({
        "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": {"content": text}}],
    })


def _usage(completion_tokens):
    return _sse({
        "object": "chat.completion.chunk",
        "choices": [],
        "usage": {
            "prompt_tokens": 7,
            "completion_tokens": completion_tokens,
            "total_tokens": 7 + completion_tokens,
        },
    })


_STREAMS = {
    "error_first": [_sse(_ERROR), _DONE],
    "flat_error_first": [_sse(_FLAT_ERROR), _DONE],
    "error_after_output": [_chunk("par"), _chunk("tial"), _usage(2), _sse(_ERROR), _DONE],
    "flat_error_after_output": [
        _chunk("par"),
        _chunk("tial"),
        _usage(2),
        _sse(_FLAT_ERROR),
        _DONE,
    ],
    "completed": [_chunk("par"), _chunk("tial"), _usage(2), _DONE],
}


async def _execute(chunks, *, stream=True, status=200):
    async def complete(request):
        await request.read()
        if not stream:
            return web.Response(status=status, body=b'{"error":{"message":"rejected"}}')
        response = web.StreamResponse(
            status=status, headers={"Content-Type": "text/event-stream"},
        )
        await response.prepare(request)
        await response.write(b"".join(chunks))
        return response

    app = web.Application()
    app.router.add_post("/", complete)
    async with TestServer(app) as server:
        native = _native.create_trial("openai-chat")
        try:
            return await _request(native, dict(
                url=str(server.make_url("/")), method="POST", connection_scope="trial",
                body_length=0, stream=stream, timeout=2, retain=False,
            ))
        finally:
            await native.close()


def _clocks(value):
    ttft = e2e = None
    if value.samples and value.started_ns is not None:
        ttft = (value.samples[0][0] - value.started_ns) / 1e6
    if value.started_ns is not None and value.completed_ns is not None:
        e2e = (value.completed_ns - value.started_ns) / 1e6
    return ttft, e2e


def _success_contribution(value):
    """Success-only TTFT and completion tokens. Failures contribute nothing."""
    if value.status != "succeeded":
        return 0, 0, 0
    ttft_ms, _e2e = _clocks(value)
    tokens = int(value.usage.get("completion_tokens") or 0)
    return 1, 0 if ttft_ms is None else ttft_ms, tokens


def _assert_failed_in_band(value):
    assert value.status == "failed", value.error
    assert value.error == "ProtocolError"
    assert value.http_status == 200
    assert value.error_origin == "protocol"
    succeed, ttft, tokens = _success_contribution(value)
    assert (succeed, ttft, tokens) == (0, 0, 0)
    ttft_ms, e2e_ms = _clocks(value)
    # A wrongly recorded success with these clocks would meet the SLO and count as good.
    score = score_recorded(
        [(value.status, ttft_ms, e2e_ms, value.usage.get("completion_tokens"))],
        _SLO,
    )
    assert score.combined.conforming == 0
    assert score.combined.determined == 1
    assert score.conforming_tokens == 0


async def test_error_first_is_failed():
    value = await _execute(_STREAMS["error_first"])
    _assert_failed_in_band(value)
    assert len(value.samples) == 0


async def test_flat_error_first_is_failed():
    value = await _execute(_STREAMS["flat_error_first"])
    _assert_failed_in_band(value)
    assert len(value.samples) == 0


async def test_error_after_output_is_failed():
    value = await _execute(_STREAMS["error_after_output"])
    _assert_failed_in_band(value)
    assert len(value.samples) == 2
    assert value.usage.get("completion_tokens") == 2


async def test_flat_error_after_output_is_failed():
    value = await _execute(_STREAMS["flat_error_after_output"])
    _assert_failed_in_band(value)
    assert len(value.samples) == 2
    assert value.usage.get("completion_tokens") == 2


async def test_completed_stream_stays_succeeded():
    value = await _execute(_STREAMS["completed"])
    assert value.status == "succeeded", value.error
    assert value.error is None
    assert value.http_status == 200
    assert value.output_chars == len("partial")
    assert value.usage["prompt_tokens"] == 7
    assert value.usage["completion_tokens"] == 2
    assert len(value.samples) == 2
    succeed, ttft, tokens = _success_contribution(value)
    assert succeed == 1
    assert ttft >= 0
    assert tokens == 2
    ttft_ms, e2e_ms = _clocks(value)
    score = score_recorded([(value.status, ttft_ms, e2e_ms, tokens)], _SLO)
    assert score.combined.conforming == 1
    assert score.combined.determined == 1
    assert score.conforming_tokens == 2


async def test_http_error_status_stays_service_failure():
    for status in (400, 500):
        value = await _execute([], stream=False, status=status)
        assert value.status == "failed"
        assert value.error_origin == "service"
        assert value.http_status == status
        assert value.error == f"HTTP {status}: upstream request rejected"
        assert len(value.samples) == 0
        succeed, ttft, tokens = _success_contribution(value)
        assert (succeed, ttft, tokens) == (0, 0, 0)
        score = score_recorded(
            [(value.status, None, None, value.usage.get("completion_tokens"))],
            _SLO,
        )
        assert score.combined.conforming == 0
        assert score.combined.determined == 1
        assert score.conforming_tokens == 0
