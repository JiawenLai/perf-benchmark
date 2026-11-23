"""Request preparation contracts exercised through the real Chat runtime."""

from __future__ import annotations

import json

import jinja2
import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime


def _runtime(ctx, *, request_parameters=None, **settings):
    plugin = OpenAIChatExecutor(validate({
        "base_url": "http://127.0.0.1:1",
        "model": "test-model",
        **settings,
    }))
    return RustHttpExecutorRuntime(
        plugin, plugin.settings_for_trial(ExecutorTrial("request-contract", request_parameters or {})),
        ctx.cancellation, "openai-chat",
    )


def _attempt(ctx, request, *, mode="snapshot", previous=()):
    payload = request if isinstance(request, bytes) else json.dumps(request).encode()
    turn = Turn(
        id="current", request_payload_ref=ctx.payloads.append(payload),
        requested_output_tokens=7, context_mode=mode,
    )
    session = Session(id="request-contract", turns=[*previous, turn])
    session.link()
    ctx.payloads.seal()
    return AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads)


@pytest.mark.parametrize("key, value", [("temperature", 0.2), ("max_tokens", None)])
async def test_snapshot_extension_collision_fails_without_retaining_payload_views(trial_context, key, value):
    ctx = trial_context("executor")
    attempt = _attempt(ctx, {
        "messages": [{"role": "user", "content": "hello"}], key: 1,
    })
    runtime = _runtime(ctx, request_parameters={key: value})
    try:
        with pytest.raises(ValueError, match="request parameters conflict with dataset fields") as failure:
            await runtime.prepare_attempt(attempt)
    finally:
        await runtime.close()
    # Keep the traceback alive: relying on collection instead of release leaks mmap views.
    assert failure.value.__traceback__ is not None
    ctx.payloads.close()


async def test_snapshot_combined_parameters_enforce_inline_limit(trial_context):
    # This extension alone fits the limit; the complete generated parameters do not.
    ctx = trial_context("executor")
    attempt = _attempt(ctx, {"messages": [{"role": "user", "content": "hello"}]})
    runtime = _runtime(ctx, request_parameters={"extension": "x" * 65500})
    try:
        with pytest.raises(ValueError, match="inline request parameters exceed") as failure:
            await runtime.prepare_attempt(attempt)
    finally:
        await runtime.close()
    assert failure.value.__traceback__ is not None
    ctx.payloads.close()


@pytest.mark.parametrize("mode", ["snapshot", "recorded"])
async def test_profile_failure_releases_constructed_body_with_retained_traceback(
    trial_context, monkeypatch, mode,
):
    # Removing body.release from the profile-error path makes BlobStore.close fail.
    from perf_benchmark.plugins.executor.openai_chat import request as request_module

    ctx = trial_context("executor")
    message = {"role": "user", "content": "profile failure must release this body"}
    attempt = _attempt(ctx, {"messages": [message]} if mode == "snapshot" else message, mode=mode)
    runtime = _runtime(ctx)
    original = request_module.request_profile

    def fail_profile(*args):
        original(*args)
        raise RuntimeError("profile construction failed")

    monkeypatch.setattr(request_module, "request_profile", fail_profile)
    try:
        with pytest.raises(RuntimeError, match="profile construction failed") as failure:
            await runtime.prepare_attempt(attempt)
    finally:
        await runtime.close()
    assert failure.value.__traceback__ is not None
    ctx.payloads.close()


@pytest.mark.parametrize(
    "mode,payload,match",
    [
        ("snapshot", b"[]", "requires a JSON object snapshot"),
        ("recorded", b"[]", "requires object messages"),
    ],
)
async def test_qwen_adapter_rejects_non_object_payload_and_releases_views(
    trial_context, mode, payload, match,
):
    # Malformed source values must fail before a body can be submitted to transport.
    ctx = trial_context("executor")
    attempt = _attempt(ctx, payload, mode=mode)
    runtime = _runtime(ctx, qwen_mid_system="render_in_place")
    try:
        with pytest.raises(ValueError, match=match) as failure:
            await runtime.prepare_attempt(attempt)
    finally:
        await runtime.close()
    assert failure.value.__traceback__ is not None
    ctx.payloads.close()


async def test_qwen_structured_request_without_mid_system_keeps_original_message(trial_context):
    # Injecting the override unconditionally would alter requests that need no adapter.
    ctx = trial_context("executor")
    attempt = _attempt(ctx, {"role": "user", "content": "hello"}, mode="recorded")
    runtime = _runtime(ctx, qwen_mid_system="render_in_place")
    try:
        prepared = await runtime.prepare_attempt(attempt)
        body = json.loads(b"".join(prepared.body.segments))
        assert body == {
            "model": "test-model", "max_tokens": 7, "stream": True,
            "stream_options": {"include_usage": True},
            "messages": [{"role": "user", "content": "hello"}],
        }
        assert "qwen_mid_system" not in prepared.request_facts.metadata
    finally:
        await runtime.close()
        ctx.payloads.close()


async def test_qwen_recorded_history_preserves_roles_and_audits_mid_system(trial_context):
    # Skipping structured adaptation or rewriting roles would lose the required template/audit.
    ctx = trial_context("executor")
    first = Turn(
        id="first", context_mode="recorded",
        request_payload_ref=ctx.payloads.append(b'{"role":"user","content":"question"}'),
        recorded_response_payload_ref=ctx.payloads.append(
            b'{"role":"assistant","content":"recorded answer"}',
        ),
    )
    attempt = _attempt(
        ctx, {"role": "system", "content": "new constraint"},
        mode="recorded", previous=(first,),
    )
    runtime = _runtime(
        ctx, qwen_mid_system="render_in_place",
        request_parameters={"chat_template_kwargs": {"enable_thinking": False}},
    )
    try:
        prepared = await runtime.prepare_attempt(attempt)
        encoded = b"".join(prepared.body.segments)
        body = json.loads(encoded)
        assert body["messages"] == [
            {"role": "user", "content": "question"},
            {"role": "assistant", "content": "recorded answer"},
            {"role": "system", "content": "new constraint"},
        ]
        assert body["chat_template_kwargs"]["chat_template"] == body["chat_template"]
        assert body["chat_template_kwargs"]["enable_thinking"] is False
        environment = jinja2.Environment()
        environment.globals["raise_exception"] = pytest.fail
        rendered = environment.from_string(body["chat_template"]).render(
            messages=body["messages"], tools=[], add_generation_prompt=False,
            enable_thinking=False,
        )
        assert "<|im_start|>system\nnew constraint<|im_end|>" in rendered
        assert prepared.body.content_length == len(encoded)
        audit = prepared.request_facts.metadata["qwen_mid_system"]
        assert audit["source_roles"] == audit["sent_roles"] == ("user", "assistant", "system")
        assert audit["mid_system_indexes"] == (2,)
        assert audit["messages_unchanged"] is True
        assert audit["body_rewrite"] == "none"
    finally:
        await runtime.close()
        ctx.payloads.close()


async def test_first_turn_prefix_rejects_structured_request_without_user_text(trial_context):
    # Sending this body would silently claim cache isolation without inserting a marker.
    ctx = trial_context("executor")
    attempt = _attempt(ctx, {"role": "system", "content": "system only"}, mode="recorded")
    runtime = _runtime(ctx, cache_isolation="first_turn_prefix")
    try:
        with pytest.raises(ValueError, match="first_turn_prefix requires a first user text") as failure:
            await runtime.prepare_attempt(attempt)
    finally:
        await runtime.close()
    assert failure.value.__traceback__ is not None
    ctx.payloads.close()
