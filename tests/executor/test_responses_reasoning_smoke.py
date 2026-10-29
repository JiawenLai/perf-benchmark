"""Offline golden smoke through the Rust openai-responses decoder.

Replays examples/protocol/samples/responses-reasoning-stream.json as SSE into the
production ``openai-responses`` runtime. Shape checks in test_protocol_fixtures.py
do not feed this decoder. Event roles: examples/protocol/README.md.
Aligned with vLLM https://github.com/vllm-project/vllm/pull/59489.
"""
import json
from pathlib import Path

import pytest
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


def _terminal_events(status, *, reason=None, error_marker="null", code="server_error"):
    response = {
        "status": status,
        "output": [{"type": "reasoning"}],
        "usage": {"input_tokens": 75, "output_tokens": 30, "total_tokens": 105,
                  "input_tokens_details": {"cached_tokens": 0}},
    }
    if reason is not None:
        response["incomplete_details"] = {"reason": reason}
    if error_marker == "null":
        response["error"] = None
    elif error_marker == "object":
        response["error"] = {"code": code, "message": "private generated diagnostic"}
    return [
        {"type": "response.reasoning_text.delta", "delta": "reason"},
        {"type": f"response.{status}", "response": response},
    ]


async def test_budget_incomplete_is_semantic_terminal_and_preserves_usage(trial_context, stage_context):
    result = await _run(trial_context, stage_context, _terminal_events(
        "incomplete", reason="max_output_tokens"))
    assert result.status == "succeeded", result.error
    assert result.error is None and result.error_origin is None
    assert result.request.finish_reason == "incomplete"
    assert result.request.incomplete_reason == "max_output_tokens"
    assert result.request.response_error is False
    assert result.request.response_error_code is None
    assert result.request.output_kind == "non_text"
    assert result.request.output_chars == 0
    assert result.usage == {"prompt_tokens": 75, "completion_tokens": 30,
                            "total_tokens": 105, "cached_tokens": 0}
    assert [(bits, chars) for _at, chars, bits in result.trace.samples] == [(2, 6)]


@pytest.mark.parametrize("usage,error_marker,expected_usage,reported", [
    ({"input_tokens": 75, "output_tokens": 32, "total_tokens": 107,
      "input_tokens_details": {"cached_tokens": 0}}, "missing",
     {"prompt_tokens": 75, "completion_tokens": 32, "total_tokens": 107, "cached_tokens": 0}, None),
    ({"output_tokens": 32}, "null", {"completion_tokens": 32}, False),
    ({"input_tokens": 0, "output_tokens": 0}, "missing",
     {"prompt_tokens": 0, "completion_tokens": 0}, None),
    ({}, "missing", {}, None),
    (None, "missing", {}, None),
])
async def test_vllm_completed_budget_terminal_succeeds_with_observed_usage(
    trial_context, stage_context, usage, error_marker, expected_usage, reported,
):
    terminal = _terminal_events("incomplete", reason="max_output_tokens", error_marker=error_marker)[-1]
    terminal["type"] = "response.completed"
    terminal["response"]["usage"] = usage
    events = [{"type": "response.reasoning_text.delta", "delta": "r"} for _ in range(32)]
    result = await _run(trial_context, stage_context, [*events, terminal])
    assert result.status == "succeeded", result.error
    assert result.error is None and result.error_origin is None
    assert result.request.finish_reason == "incomplete"
    assert result.request.incomplete_reason == "max_output_tokens"
    assert result.request.response_error is reported
    assert result.request.response_error_code is None
    assert result.usage == expected_usage
    assert result.request.output_kind == "non_text" and result.request.output_chars == 0
    assert _pairs(result) == [(REASONING, 1)] * 32
    times = [at for at, _chars, _bits in result.trace.samples]
    assert result.request.started_ns <= times[0] <= times[-1] <= result.request.response_completed_ns
    assert result.request.first_output_ns == times[0] and result.request.last_output_ns == times[-1]


@pytest.mark.parametrize("usage,error_marker,expected_usage", [
    ({"output_tokens": 32}, "object", {"completion_tokens": 32}),
    ({"input_tokens": 75, "output_tokens": 32, "total_tokens": 107,
      "input_tokens_details": {"cached_tokens": 0}}, "object",
     {"prompt_tokens": 75, "completion_tokens": 32, "total_tokens": 107, "cached_tokens": 0}),
    ({"input_tokens": -1}, "missing", {}),
])
async def test_contradictory_terminal_remains_protocol_error_with_observed_facts(
    trial_context, stage_context, usage, error_marker, expected_usage,
):
    terminal = _terminal_events("incomplete", reason="max_output_tokens", error_marker=error_marker)[-1]
    terminal["type"] = "response.completed"
    terminal["response"]["usage"] = usage
    terminal["response"]["output"] = [{
        "type": "message", "content": [{"type": "output_text", "text": "terminal snapshot must not count"}],
    }]
    events = [{"type": "response.reasoning_text.delta", "delta": "r"} for _ in range(32)]
    result = await _run(trial_context, stage_context, [*events, terminal])
    assert result.status == "failed"
    assert result.error == "ProtocolError" and result.error_origin == "protocol"
    assert result.retryable is False
    assert result.request.finish_reason == "incomplete"
    assert result.request.incomplete_reason == "max_output_tokens"
    assert result.request.response_error is {"missing": None, "null": False, "object": True}[error_marker]
    assert result.request.response_error_code == ("server_error" if error_marker == "object" else None)
    assert result.usage == expected_usage
    assert result.request.output_kind == "non_text" and result.request.output_chars == 0
    assert _pairs(result) == [(REASONING, 1)] * 32
    times = [at for at, _chars, _bits in result.trace.samples]
    assert result.request.started_ns <= times[0] <= times[-1] <= result.request.response_completed_ns
    assert result.request.first_output_ns == times[0] and result.request.last_output_ns == times[-1]
    assert "private generated diagnostic" not in str(result)


@pytest.mark.parametrize("status,reason,event_type", [
    ("incomplete", "content_filter", "response.completed"),
    ("incomplete", "unknown_reason", "response.completed"),
    ("incomplete", None, "response.completed"),
    ("failed", None, "response.completed"),
    ("completed", None, "response.incomplete"),
    ("incomplete", "max_output_tokens", "response.failed"),
])
async def test_true_terminal_contradictions_remain_protocol_error(
    trial_context, stage_context, status, reason, event_type,
):
    terminal = _terminal_events(status, reason=reason, error_marker="null")[-1]
    terminal["type"] = event_type
    terminal["response"]["output"] = [{
        "type": "message", "content": [{"type": "output_text", "text": "terminal snapshot must not count"}],
    }]
    result = await _run(trial_context, stage_context, [
        {"type": "response.reasoning_text.delta", "delta": "r"}, terminal,
    ])
    assert result.status == "failed"
    assert result.error == "ProtocolError" and result.error_origin == "protocol"
    assert result.retryable is False
    assert result.request.finish_reason == status
    assert result.request.incomplete_reason == reason
    assert result.request.response_error is False
    assert result.usage == {
        "prompt_tokens": 75, "completion_tokens": 30, "total_tokens": 105, "cached_tokens": 0,
    }
    assert result.request.output_kind == "non_text" and result.request.output_chars == 0
    assert _pairs(result) == [(REASONING, 1)]


@pytest.mark.parametrize("reason,error_marker", [
    ("content_filter", "null"), ("unknown_reason", "null"), (None, "null"),
    ("max_output_tokens", "missing"),
])
async def test_other_incomplete_states_remain_strict(
    trial_context, stage_context, reason, error_marker,
):
    result = await _run(trial_context, stage_context, _terminal_events(
        "incomplete", reason=reason, error_marker=error_marker))
    assert result.status == "failed"
    assert result.error == "ResponseIncomplete" and result.error_origin == "service"
    assert result.retryable is False
    assert result.request.finish_reason == "incomplete"
    assert result.request.incomplete_reason == reason
    assert result.request.response_error is (False if error_marker == "null" else None)
    assert result.usage["completion_tokens"] == 30


@pytest.mark.parametrize("status,reason", [
    ("failed", None), ("incomplete", "max_output_tokens"), ("completed", None),
])
async def test_reported_response_error_is_not_budget_success(
    trial_context, stage_context, status, reason,
):
    result = await _run(trial_context, stage_context, _terminal_events(
        status, reason=reason, error_marker="object"))
    assert result.status == "failed"
    assert result.error == "ResponseFailed" and result.error_origin == "service"
    assert result.retryable is False
    assert result.request.finish_reason == status
    assert result.request.response_error is True
    assert result.request.response_error_code == "server_error"
    assert result.usage["completion_tokens"] == 30
    assert "private generated diagnostic" not in str(result)


async def test_explicit_failed_with_null_error_remains_failed(trial_context, stage_context):
    result = await _run(trial_context, stage_context, _terminal_events("failed"))
    assert result.status == "failed"
    assert result.error == "ResponseFailed" and result.error_origin == "service"
    assert result.request.finish_reason == "failed"
    assert result.request.response_error is False


@pytest.mark.parametrize("error_marker,reported", [("null", False), ("missing", None)])
async def test_completed_preserves_whether_error_was_reported(
    trial_context, stage_context, error_marker, reported,
):
    result = await _run(trial_context, stage_context, _terminal_events(
        "completed", error_marker=error_marker))
    assert result.status == "succeeded"
    assert result.request.finish_reason == "completed"
    assert result.request.response_error is reported
    assert result.request.incomplete_reason is None


@pytest.mark.parametrize("code", ["unsafe code with spaces", "x" * 129])
async def test_error_code_never_copies_free_form_diagnostic(
    trial_context, stage_context, code,
):
    result = await _run(trial_context, stage_context, _terminal_events(
        "failed", error_marker="object", code=code))
    assert result.status == "failed"
    assert result.request.response_error is True
    assert result.request.response_error_code is None
