"""Opt-in Qwen mid-system template keeps openai-messages roles on the wire."""

from __future__ import annotations

import json
import logging

from aiohttp import web
from aiohttp.test_utils import TestServer
import jinja2
import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan, ExecutorTrial
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
from perf_benchmark.plugins.executor.openai_chat.qwen_mid_system import (
    apply_to_parameters,
    patched_template,
    stock_template,
)
from perf_benchmark.plugins.executor.openai_completions import validate as validate_completions
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime


MID_SYSTEM = "MID_SYSTEM_SENTINEL"
TOOL_RESULT = "TOOL_RESULT_SENTINEL"
LEADING = "LEADING_SYSTEM"


def _request():
    return {
        "messages": [
            {"role": "system", "content": LEADING},
            {"role": "user", "content": "Please fix the bug."},
            {
                "role": "assistant",
                "content": "I will call a tool.",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": {"path": "a.py"}},
                    }
                ],
            },
            {"role": "tool", "content": TOOL_RESULT, "tool_call_id": "call_1"},
            {"role": "system", "content": MID_SYSTEM},
            {"role": "user", "content": "Continue."},
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
                },
            }
        ],
    }


def _render(template, request):
    environment = jinja2.Environment()
    environment.globals["raise_exception"] = _raise
    environment.filters["tojson"] = lambda value: json.dumps(value, ensure_ascii=False)
    return environment.from_string(template).render(
        messages=request["messages"],
        tools=request.get("tools"),
        add_generation_prompt=True,
    )


def _raise(message):
    raise jinja2.TemplateError(message)


def _settings(**extra):
    return {
        "base_url": "http://127.0.0.1:1",
        "model": "Qwen3.5-4B",
        "max_tokens": 8,
        **extra,
    }


async def _snapshot(ctx, request):
    payload = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()
    return Turn(
        id="turn",
        request_payload_ref=ctx.payloads.append(payload),
        reference_output_tokens=3,
        requested_output_tokens=3,
        context_mode="snapshot",
    ), payload


def _runtime(settings, ctx, request_parameters=None):
    plugin = OpenAIChatExecutor(validate(settings))
    return RustHttpExecutorRuntime(plugin, plugin.settings_for_trial(ExecutorTrial("trial", request_parameters or {})),
                                   ctx.cancellation, "openai-chat")


async def _prepare(runtime, session, turn, ctx):
    return await runtime.prepare_attempt(
        AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads)
    )


async def _wire(ctx, request, settings, request_parameters=None):
    runtime = _runtime(settings, ctx, request_parameters)
    turn, payload = await _snapshot(ctx, request)
    ctx.payloads.seal()
    prepared = await _prepare(runtime, Session(turns=[turn], id="session-qwen"), turn, ctx)
    try:
        raw = b"".join(bytes(segment) for segment in prepared.body.segments)
        facts = dict(prepared.spec.request_facts.metadata)
    finally:
        await runtime.release(prepared)
    return json.loads(raw), facts, payload, raw


def test_stock_template_rejects_mid_system_and_patch_renders_it_in_place():
    request = _request()
    with pytest.raises(jinja2.TemplateError, match="System message must be at the beginning."):
        _render(stock_template(), request)
    rendered = _render(patched_template(), request)
    assert f"<|im_start|>system\n{MID_SYSTEM}<|im_end|>" in rendered
    assert LEADING in rendered
    assert TOOL_RESULT in rendered
    assert "<tool_response>" in rendered
    assert "read_file" in rendered
    assert stock_template().count("System message must be at the beginning.") == 1
    assert "System message must be at the beginning." not in patched_template()


def test_apply_refuses_to_replace_roles_or_an_existing_template():
    request = _request()
    original = json.loads(json.dumps(request))
    parameters = {"chat_template_kwargs": {"enable_thinking": False}}
    audit = apply_to_parameters(parameters, request)
    assert request["messages"] == original["messages"]
    assert request["tools"] == original["tools"]
    assert audit["source_roles"] == audit["sent_roles"]
    assert audit["source_roles"][4] == "system"
    assert audit["mid_system_indexes"] == [4]
    assert audit["messages_unchanged"] is True
    assert audit["body_rewrite"] == "none"
    assert parameters["chat_template_kwargs"]["enable_thinking"] is False
    assert parameters["chat_template"] == patched_template()
    untouched = _request()
    assert apply_to_parameters({}, {"messages": untouched["messages"][:1]}) is None
    with pytest.raises(ValueError, match="refuses to replace an existing chat_template"):
        apply_to_parameters({"chat_template": "already"}, _request())


def test_default_chat_settings_leave_mid_system_roles_on_the_wire():
    assert (
        validate({"base_url": "http://127.0.0.1:1", "model": "Qwen3.5-4B"})["qwen_mid_system"]
        == "off"
    )
    with pytest.raises(ValueError, match="qwen_mid_system must be off or render_in_place"):
        validate({"base_url": "http://127.0.0.1:1", "model": "m", "qwen_mid_system": "strip"})
    with pytest.raises(ValueError, match="unknown openai-completions settings"):
        validate_completions(
            {
                "base_url": "http://127.0.0.1:1",
                "model": "m",
                "qwen_mid_system": "render_in_place",
            }
        )


async def test_default_request_does_not_attach_a_template(trial_context):
    ctx = trial_context("executor")
    body, facts, payload, raw = await _wire(ctx, _request(), _settings())
    assert body["messages"] == _request()["messages"]
    assert body["tools"] == _request()["tools"]
    assert body["messages"][4] == {"role": "system", "content": MID_SYSTEM}
    assert "chat_template" not in body
    assert "chat_template_kwargs" not in body
    assert "qwen_mid_system" not in facts
    assert payload[1:-1] in raw
    with pytest.raises(jinja2.TemplateError, match="System message must be at the beginning."):
        _render(stock_template(), body)


async def test_render_in_place_is_auditable_and_preserves_snapshot_bytes(
    trial_context,
    caplog,
):
    caplog.set_level(
        logging.INFO, logger="perf_benchmark.plugins.executor.openai_chat.qwen_mid_system"
    )
    ctx = trial_context("executor")
    request = _request()
    body, facts, payload, raw = await _wire(
        ctx,
        request,
        _settings(qwen_mid_system="render_in_place"),
    )
    assert body["messages"] == request["messages"]
    assert body["tools"] == request["tools"]
    assert body["messages"][4]["role"] == "system"
    assert body["chat_template"] == patched_template()
    assert body["chat_template_kwargs"]["chat_template"] == patched_template()
    assert payload[1:-1] in raw
    audit = facts["qwen_mid_system"]
    assert audit["source_roles"] == audit["sent_roles"]
    assert audit["roles_unchanged"] is True
    assert audit["messages_unchanged"] is True
    assert audit["tools_unchanged"] is True
    assert audit["tool_messages_unchanged"] is True
    assert audit["body_rewrite"] == "none"
    assert audit["mid_system_indexes"] == (4,)
    assert MID_SYSTEM not in caplog.text
    assert TOOL_RESULT not in caplog.text
    assert "render_in_place" in caplog.text
    rendered = _render(body["chat_template"], body)
    assert f"<|im_start|>system\n{MID_SYSTEM}<|im_end|>" in rendered
    assert TOOL_RESULT in rendered
    with pytest.raises(jinja2.TemplateError, match="System message must be at the beginning."):
        _render(stock_template(), body)


async def test_strategy_leaves_conversations_without_mid_system_unchanged(trial_context):
    ctx = trial_context("executor")
    request = {
        "messages": [{"role": "system", "content": LEADING}, {"role": "user", "content": "hi"}]
    }
    body, facts, payload, raw = await _wire(
        ctx,
        request,
        _settings(qwen_mid_system="render_in_place"),
    )
    assert "chat_template" not in body
    assert "qwen_mid_system" not in facts
    assert payload[1:-1] in raw


async def test_existing_template_kwargs_merge_without_rewriting_messages(trial_context):
    ctx = trial_context("executor")
    request = _request()
    request["chat_template_kwargs"] = {"enable_thinking": False}
    body, facts, _payload, _raw = await _wire(
        ctx,
        request,
        _settings(qwen_mid_system="render_in_place"),
        request_parameters={"chat_template_kwargs": {"preserve_thinking": False}},
    )
    assert body["messages"] == _request()["messages"]
    assert body["tools"] == _request()["tools"]
    assert body["chat_template_kwargs"]["enable_thinking"] is False
    assert body["chat_template_kwargs"]["preserve_thinking"] is False
    assert body["chat_template_kwargs"]["chat_template"] == patched_template()
    assert facts["qwen_mid_system"]["body_rewrite"] == "envelope_chat_template_only"
    assert facts["qwen_mid_system"]["messages_unchanged"] is True


async def test_strategy_refuses_to_overwrite_a_caller_template(trial_context):
    ctx = trial_context("executor")
    runtime = _runtime(
        _settings(qwen_mid_system="render_in_place"),
        ctx, {"chat_template": "caller"},
    )
    turn, _payload = await _snapshot(ctx, _request())
    ctx.payloads.seal()
    with pytest.raises(ValueError, match="refuses to replace an existing chat_template"):
        await _prepare(runtime, Session(turns=[turn], id="session-qwen-refuse"), turn, ctx)


async def test_mid_system_transport_succeeds_only_with_the_strategy(trial_context):  # noqa: PLR0914
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body)
        template = body.get("chat_template") or stock_template()
        try:
            _render(template, body)
        except jinja2.TemplateError as exc:
            return web.Response(status=400, text=str(exc))
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        usage = {"prompt_tokens": 11, "completion_tokens": 2, "total_tokens": 13}
        await response.write(
            f"data: {json.dumps({'choices': [{'delta': {'content': 'ok'}, 'finish_reason': 'stop'}]})}\n\n".encode()
        )
        await response.write(f"data: {json.dumps({'choices': [], 'usage': usage})}\n\n".encode())
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    base = str(server.make_url("")).rstrip("/")
    try:
        failed = await _exchange(trial_context, base, _settings())
        succeeded = await _exchange(
            trial_context,
            base,
            _settings(qwen_mid_system="render_in_place"),
        )
    finally:
        await server.close()
    assert failed.status == "failed"
    assert failed.usage == {}
    assert "chat_template" not in received[0]
    assert received[0]["messages"][4]["role"] == "system"
    assert succeeded.status == "succeeded"
    assert succeeded.usage["prompt_tokens"] == 11
    assert succeeded.usage["completion_tokens"] == 2
    assert received[1]["messages"] == received[0]["messages"]
    assert received[1]["tools"] == received[0]["tools"]
    assert received[1]["chat_template"] == patched_template()


async def _exchange(trial_context, base, settings):
    ctx = trial_context("executor")
    settings = {**settings, "base_url": base}
    runtime = _runtime(settings, ctx)
    turn, _payload = await _snapshot(ctx, _request())
    ctx.payloads.seal()
    session = Session(turns=[turn], id="session-qwen-transport")
    session.link()
    try:
        await runtime.prepare()
        prepared = await _prepare(runtime, session, turn, ctx)
        return await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
    finally:
        await runtime.close()
