"""Offline golden smoke through the Rust openai-responses decoder.

Replays examples/protocol/samples/responses-reasoning-stream.json as SSE into the
production ``openai-responses`` runtime. Shape checks in test_protocol_fixtures.py
do not feed this decoder. Event roles: examples/protocol/README.md.
Aligned with vLLM https://github.com/vllm-project/vllm/pull/59489.
"""
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan, ExecutorTrial
from perf_benchmark.plugins.executor import openai_responses
from perf_benchmark.runtime.attempt import AttemptSignal

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "protocol" / "samples" / "responses-reasoning-stream.json"
REASONING = 2
CONTENT = 1


def _events():
    events = json.loads(SAMPLE.read_text(encoding="utf-8"))
    assert isinstance(events, list) and events[-1]["type"] == "response.completed"
    return events


def _sse(events):
    return b"".join(
        b"data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode() + b"\n\n"
        for event in events
    )


async def _run(trial_context, stage_context, events):
    body = _sse(events)

    async def handle(request):
        received = await request.json()
        assert received["input"] == "question" and received["stream"] is True
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(body)
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post("/v1/responses", handle)
    async with TestServer(app) as server:
        plugin = openai_responses.ResponsesExecutor(openai_responses.validate({
            "base_url": str(server.make_url("")).rstrip("/"), "model": "mock", "stream": True,
        }))
        ctx = trial_context("executor")
        turn = Turn(
            id="t", request_payload_ref=ctx.payloads.append(b'{"input":"question"}'),
            input_kind="responses", profile=RequestProfile(input_items=1),
        )
        session = Session(turns=[turn], id="responses-smoke")
        session.link()
        ctx.payloads.seal()
        runtime = await plugin.create_runtime(ExecutorTrial("trial"), stage_context("executor"))
        try:
            await runtime.prepare()
            prepared = await runtime.prepare_attempt(
                AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
            return await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
        finally:
            await runtime.close()
            ctx.payloads.close()


def _pairs(result):
    return [(components, chars) for _at, chars, components in result.trace.samples]


async def test_golden_responses_stream_feeds_rust_decoder(trial_context, stage_context):
    events = _events()
    result = await _run(trial_context, stage_context, events)
    assert result.status == "succeeded", result.error
    assert result.error is None
    pairs = _pairs(result)
    assert sum(bit == REASONING for bit, _chars in pairs) >= 1
    assert sum(bit == CONTENT for bit, _chars in pairs) >= 1
    assert pairs == [(REASONING, 3), (REASONING, 10), (CONTENT, 1), (CONTENT, 1)]
    assert result.request.output_chars == 2
    assert result.request.finish_reason == "completed"
    assert result.usage == {
        "prompt_tokens": 11,
        "completion_tokens": 8,
        "total_tokens": 19,
        "cached_tokens": 0,
    }


async def test_empty_reasoning_delta_samples_without_double_counting(trial_context, stage_context):
    events = _events()
    inserted = []
    placed = False
    for event in events:
        if not placed and event["type"] == "response.reasoning_text.delta":
            inserted.append({"type": "response.reasoning_text.delta", "delta": ""})
            placed = True
        inserted.append(event)
    assert placed
    result = await _run(trial_context, stage_context, inserted)
    assert result.status == "succeeded", result.error
    assert _pairs(result) == [
        (REASONING, 0), (REASONING, 3), (REASONING, 10), (CONTENT, 1), (CONTENT, 1),
    ]
    assert result.request.output_chars == 2


async def test_succeeded_without_completed_is_incomplete(trial_context, stage_context):
    events = [event for event in _events() if event["type"] != "response.completed"]
    assert events and all(event["type"] != "response.incomplete" for event in events)
    result = await _run(trial_context, stage_context, events)
    assert result.status == "failed"
    assert result.error == "IncompleteResponse"
    assert result.error_origin == "protocol"
    assert _pairs(result) == [(REASONING, 3), (REASONING, 10), (CONTENT, 1), (CONTENT, 1)]
