"""Chat content boundaries preserve wire facts and reject malformed inputs."""

import json

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.core.profiles import Continuation, RequestProfile
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
from perf_benchmark.plugins.executor.openai_chat.content import (
    read_chat_request,
    template_messages,
)


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


@pytest.fixture
def payloads():
    store = BlobStore()
    yield store
    store.close()


def _turn(payloads, message, *, identifier="current", mode="snapshot", profile=None):
    return Turn(
        id=identifier,
        request_payload_ref=payloads.append(_encode(message)),
        requested_output_tokens=8,
        context_mode=mode,
        profile=profile,
    )


async def _prepare(payloads, turns, *, history=None, request_parameters=None, **settings):
    plugin = OpenAIChatExecutor(validate({
        "base_url": "http://127.0.0.1:1",
        "model": "test-model",
        **settings,
    }))
    payloads.seal()
    value = AttemptInput.capture(
        Session(id="session", turns=turns), turns[-1], history or {},
        attempt=1, payloads=payloads,
    )
    spec = plugin.build_request(value, plugin.settings_for_trial(ExecutorTrial("trial", request_parameters or {})))
    body = await spec.build_body(spec)
    try:
        raw = b"".join(body.segments)
        assert body.content_length == len(raw)
        return json.loads(raw), spec.request_facts.profile
    finally:
        body.release()


@pytest.mark.parametrize("snapshot", [
    pytest.param({}, id="missing-messages"),
    pytest.param({"messages": None}, id="null-messages"),
    pytest.param({"messages": []}, id="empty-messages"),
    pytest.param({"messages": {}}, id="object-messages"),
    pytest.param({"messages": [{"role": "user", "content": "q"}, "invalid"]},
                 id="non-object-message"),
])
async def test_qwen_snapshot_rejects_missing_or_malformed_messages(payloads, snapshot):
    # Removing structural validation must not let malformed snapshots reach transport.
    turn = _turn(payloads, snapshot)
    with pytest.raises(ValueError, match="non-empty messages array of objects") as failure:
        await _prepare(payloads, [turn], qwen_mid_system="render_in_place")
    assert failure.value.__traceback__ is not None
    payloads.close()


@pytest.mark.parametrize("message", [
    pytest.param({"content": "q"}, id="missing-role"),
    pytest.param({"role": None, "content": "q"}, id="null-role"),
    pytest.param({"role": 7, "content": "q"}, id="numeric-role"),
])
async def test_qwen_snapshot_rejects_non_string_roles(payloads, message):
    turn = _turn(payloads, {"messages": [message]})
    with pytest.raises(TypeError, match="string message roles") as failure:
        await _prepare(payloads, [turn], qwen_mid_system="render_in_place")
    assert failure.value.__traceback__ is not None
    payloads.close()


@pytest.mark.parametrize("location", ["snapshot", "request_parameters"])
@pytest.mark.parametrize("kwargs", [[], "invalid", 7])
async def test_qwen_rejects_non_object_template_kwargs(payloads, location, kwargs):
    request = {"messages": [
        {"role": "user", "content": "q"},
        {"role": "system", "content": "later policy"},
    ]}
    extra = {}
    if location == "snapshot":
        request["chat_template_kwargs"] = kwargs
    else:
        extra["chat_template_kwargs"] = kwargs
    turn = _turn(payloads, request)
    with pytest.raises(TypeError, match="chat_template_kwargs must be an object") as failure:
        await _prepare(payloads, [turn], qwen_mid_system="render_in_place", request_parameters=extra)
    assert failure.value.__traceback__ is not None
    payloads.close()


@pytest.mark.parametrize("entrypoint", ["request-builder", "offline-reader"])
async def test_chat_rejects_unknown_history_mode_and_releases_views(payloads, entrypoint):
    first = _turn(payloads, {"role": "user", "content": "first"}, identifier="first")
    current = _turn(payloads, {"role": "user", "content": "second"}, mode="unknown")
    with pytest.raises(ValueError, match="unsupported context mode: unknown") as failure:
        if entrypoint == "request-builder":
            await _prepare(payloads, [first, current])
        else:
            payloads.seal()
            read_chat_request(Session(id="session", turns=[first, current]), current, payloads)
    # Closing mmap while the failure traceback still exists detects unreleased views.
    assert failure.value.__traceback__ is not None
    payloads.close()


async def test_missing_live_response_releases_views_after_retained_response_bytes(payloads):
    turns = [
        _turn(payloads, {"role": "user", "content": name}, identifier=name, mode="live")
        for name in ("first", "second", "third")
    ]
    turns[0].status = turns[1].status = "succeeded"
    history = {"first": Continuation(b'{"role":"assistant","content":"first answer"}')}
    with pytest.raises(RuntimeError, match="previous Turn payload is unavailable: second") as failure:
        await _prepare(payloads, turns, history=history)
    assert failure.value.__traceback__ is not None
    payloads.close()


@pytest.mark.parametrize("mode", ["recorded", "live"])
async def test_history_with_different_tokenizers_keeps_counts_but_drops_token_estimates(
    payloads, mode,
):
    first = _turn(
        payloads, {"role": "system", "content": "SYS"}, identifier="first", mode=mode,
        profile=RequestProfile(message_count=1, text_chars=3, system_chars=3,
                               developer_chars=0, system_tokens_estimate=2,
                               developer_tokens_estimate=0, tokenizer_fingerprint="tokenizer-a"),
    )
    answer = b'{"role":"assistant","content":"ok"}'
    answer_profile = RequestProfile(
        message_count=1, text_chars=2, system_chars=0, developer_chars=0,
        system_tokens_estimate=0, developer_tokens_estimate=0, tokenizer_fingerprint="tokenizer-a",
    )
    current = _turn(
        payloads, {"role": "developer", "content": "NEXT"}, mode=mode,
        profile=RequestProfile(message_count=1, text_chars=4, system_chars=0,
                               developer_chars=4, system_tokens_estimate=0,
                               developer_tokens_estimate=2, tokenizer_fingerprint="tokenizer-b"),
    )
    history = {}
    if mode == "recorded":
        first.recorded_response_payload_ref = payloads.append(answer)
        first.recorded_profile = answer_profile
    else:
        history[first.id] = Continuation(answer, answer_profile)
    wire, profile = await _prepare(payloads, [first, current], history=history)
    assert wire["messages"] == [
        {"role": "system", "content": "SYS"},
        {"role": "assistant", "content": "ok"},
        {"role": "developer", "content": "NEXT"},
    ]
    assert (profile.message_count, profile.history_message_count) == (3, 2)
    assert (profile.text_chars, profile.system_chars, profile.developer_chars) == (9, 3, 4)
    assert profile.system_tokens_estimate is None
    assert profile.developer_tokens_estimate is None
    assert profile.tokenizer_fingerprint is None


@pytest.mark.parametrize("content,expected_content", [
    pytest.param(
        {"type": "text", "text": "历史"},
        [{"type": "text", "text": "RULE\n\n"}, {"type": "text", "text": "历史"}],
        id="object-content",
    ),
    pytest.param(
        [{"type": "text", "text": "历史"},
         {"type": "image_url", "image_url": {"url": "data:image/png;base64,eA=="}}],
        [{"type": "text", "text": "RULE\n\n"}, {"type": "text", "text": "历史"},
         {"type": "image_url", "image_url": {"url": "data:image/png;base64,eA=="}}],
        id="multimodal-content",
    ),
])
async def test_system_prompt_preserves_content_parts_and_counts_only_added_text(
    payloads, content, expected_content,
):
    turn = _turn(
        payloads, {"role": "system", "name": "policy", "content": content}, mode="recorded",
        profile=RequestProfile(message_count=1, text_chars=2, system_chars=2,
                               system_tokens_estimate=1),
    )
    wire, profile = await _prepare(payloads, [turn], system_prompt="RULE")
    assert wire["messages"] == [{"role": "system", "name": "policy", "content": expected_content}]
    assert (profile.message_count, profile.text_chars, profile.system_chars) == (1, 8, 8)
    assert profile.system_tokens_estimate is None
    with payloads.view(turn.request_payload_ref) as source:
        assert json.loads(source.tobytes()) == {"role": "system", "name": "policy", "content": content}


def test_template_conversion_parses_tool_arguments_without_changing_wire_objects():
    request = {"messages": [
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call-1", "type": "function",
            "function": {"name": "lookup", "arguments": '{"query":"你好","limit":2}'},
        }]},
        {"role": "tool", "tool_call_id": "call-1", "content": "result"},
    ]}
    converted = template_messages(request)
    assert converted == [
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call-1", "type": "function",
            "function": {"name": "lookup", "arguments": {"query": "你好", "limit": 2}},
        }]},
        {"role": "tool", "tool_call_id": "call-1", "content": "result"},
    ]
    converted[0]["tool_calls"][0]["function"]["arguments"]["limit"] = 99
    assert request["messages"][0]["tool_calls"][0]["function"]["arguments"] == '{"query":"你好","limit":2}'
