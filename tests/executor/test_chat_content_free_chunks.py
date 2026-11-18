"""Golden chat SSE for vLLM #62341 streamed-output counting.

Same chunk shapes as ``tests/benchmarks/test_endpoint_request_func_timing.py``
at ``dcf8158cdc``. Content-free frames are not streamed output. A token that
renders as ``""`` is. ITL count is ``output_tokens - 1``. A stream with no
streamed output fails and contributes no ITL samples.
"""

import json
from dataclasses import replace

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark import _native
from perf_benchmark.plugins.metrics.standard.formulas import itl_values
from tests.metrics.test_groups import fact
from tests.runtime.native_support import request as _request


def _sse(payload):
    return f"data: {json.dumps(payload)}\n\n".encode()


def _chunk(delta, *, finish_reason=None):
    choice = {"index": 0, "delta": delta}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return _sse({"id": "cmpl-test", "object": "chat.completion.chunk", "choices": [choice]})


def _role_chunk():
    return _chunk({
        "role": "assistant",
        "content": "",
        "reasoning": "",
        "reasoning_content": "",
        "tool_calls": [],
    })


def _empty_chunk():
    return _chunk({})


def _token_chunk(index):
    return _chunk({"content": f"tok{index} "})


def _usage_chunk(n_tokens):
    return _sse({
        "id": "cmpl-test",
        "object": "chat.completion.chunk",
        "choices": [],
        "usage": {
            "prompt_tokens": 7,
            "completion_tokens": n_tokens,
            "total_tokens": 7 + n_tokens,
        },
    })


_DONE = b"data: [DONE]\n\n"


async def _execute(chunks, *, retain=False, capture_frames=False, capture_text=False, stream=True, plan=None):
    async def complete(request):
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream" if stream else "application/json"})
        await response.prepare(request)
        await response.write(b"".join(chunks))
        return response

    app = web.Application()
    app.router.add_post("/", complete)
    async with TestServer(app) as server:
        native = _native.create_trial("openai-chat", capture_response_frames=capture_frames,
                                      capture_response_text=capture_text)
        try:
            return await _request(native, dict(
                url=str(server.make_url("/")), method="POST", connection_scope="trial",
                body_length=0, stream=stream, timeout=2, retain=retain,
                plan=plan or {},
            ))
        finally:
            await native.close()


@pytest.mark.parametrize(("chunks", "count"), [
    ([b"data: malformed\n\n"], 0),
    ([_role_chunk(), b"data: malformed\n\n"], 1),
    ([_role_chunk(), _sse({"error": {"message": "private"}})], 2),
])
async def test_frame_capture_keeps_received_json_before_protocol_failure(chunks, count):
    value = await _execute(chunks, capture_frames=True)
    assert value.status == "failed"
    assert value.error == "ProtocolError"
    assert len(value.response_frame_ns) == count
    assert all(value.started_ns <= at <= value.completed_ns for at in value.response_frame_ns)
    assert len(value.samples) == 0


async def test_frame_capture_stops_on_the_content_trigger_after_the_role_frame():
    value = await _execute(
        [_role_chunk(), _token_chunk(0), _token_chunk(1), _usage_chunk(2), _DONE],
        capture_frames=True, plan={"after_outputs": 1},
    )
    assert value.status == "cancelled"
    assert len(value.samples) == 1
    assert len(value.response_frame_ns) == 2
    assert value.response_frame_ns[-1] == value.samples[0][0] == value.trigger_ns


@pytest.mark.parametrize(("updates", "expected_last", "expected_merged"), [
    ([{"prompt_tokens": 8, "completion_tokens": 3}, {"prompt_tokens": 5}, {}],
     {"prompt_tokens": 5}, {"prompt_tokens": 5, "completion_tokens": 3}),
    ([{}, None], None, {}),
    ([{"prompt_tokens": 4}, {"unrelated": "private"}], {}, {"prompt_tokens": 4}),
    ([{"completion_tokens": 3}, {"prompt_tokens": 0, "completion_tokens": None}],
     {"prompt_tokens": 0, "completion_tokens": None}, {"prompt_tokens": 0, "completion_tokens": 3}),
    ([{"prompt_tokens": "PRIVATE_COUNT", "completion_tokens": -1}],
     {"prompt_tokens": "invalid", "completion_tokens": "invalid"}, {}),
    ([{"prompt_tokens": 2**63, "completion_tokens": 7}],
     {"prompt_tokens": "invalid", "completion_tokens": 7}, {"completion_tokens": 7}),
    ([{"prompt_tokens": 1.5, "completion_tokens": False}],
     {"prompt_tokens": "invalid", "completion_tokens": "invalid"}, {}),
    ([{"prompt_tokens": True, "completion_tokens": None}],
     {"prompt_tokens": "invalid", "completion_tokens": None}, {}),
    ([{"prompt_tokens": 2**63 - 1, "completion_tokens": 0}],
     {"prompt_tokens": 2**63 - 1, "completion_tokens": 0}, {"prompt_tokens": 2**63 - 1, "completion_tokens": 0}),
])
async def test_frame_capture_preserves_fields_of_the_last_nonempty_usage(updates, expected_last, expected_merged):
    result = await _execute([
        _token_chunk(0), *[_sse({"usage": usage}) for usage in updates], _DONE,
    ], capture_frames=True)
    assert result.status == "succeeded"
    assert result.usage == expected_merged
    assert result.response_frame_usage == expected_last


async def test_frame_capture_skips_whole_id_and_comment_prefixed_groups():
    result = await _execute([
        b"id: one\r\n" + _role_chunk(),
        _token_chunk(0),
        _sse({"usage": {"prompt_tokens": 4, "completion_tokens": 1}}),
        b"  : trace\n" + _sse({"usage": {"prompt_tokens": 80}}),
        b"id: two\n" + _token_chunk(1),
        _DONE,
    ], capture_frames=True)
    assert result.status == "succeeded"
    assert len(result.samples) == 2
    assert result.usage == {"prompt_tokens": 80, "completion_tokens": 1}
    assert len(result.response_frame_ns) == 2
    assert result.response_frame_usage == {"prompt_tokens": 4, "completion_tokens": 1}


@pytest.mark.parametrize("prefix", [b"event: message\n", b"data:\n\n"])
async def test_frame_capture_detects_unrepresentable_groups_accepted_by_standard_chat(prefix):
    result = await _execute([prefix + _token_chunk(0), _DONE], capture_frames=True)
    assert result.status == "succeeded"
    assert len(result.samples) == 1
    assert result.response_frame_ns is None
    assert result.response_frame_usage is None


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("capture_text", [True, False])
async def test_optional_prediction_keeps_all_choices_and_reasoning_separate(stream, capture_text):
    key = "delta" if stream else "message"
    payload = {"choices": [
        {key: {"reasoning_content": "思", "reasoning": "ignored", "content": "答"}},
        {key: {"reasoning_content": "", "reasoning": "考", "content": "案"}},
    ]}
    chunks = ([b"id: skipped\n" + _chunk({"content": "ignored"}), _sse(payload), _DONE]
              if stream else [json.dumps(payload).encode()])
    result = await _execute(chunks, capture_frames=True, capture_text=capture_text, stream=stream)
    assert result.status == "succeeded"
    assert result.response_frame_prediction == (("思考", "答案") if capture_text else None)
    assert result.continuation is None


def _assert_itl(value, n_tokens):
    assert value.status == "succeeded", value.error
    assert value.usage["completion_tokens"] == n_tokens
    assert len(value.samples) == n_tokens
    assert len(value.samples) - 1 == n_tokens - 1
    item = replace(
        fact("golden", completion=n_tokens),
        response_samples=tuple(tuple(sample) for sample in value.samples),
        output_event_count=n_tokens,
        output_chars=value.output_chars,
        request_ns=value.started_ns,
        first_ns=value.samples[0][0],
        last_ns=value.samples[-1][0],
        response_completed_ns=value.completed_ns,
    )
    assert len(tuple(itl_values(item))) == n_tokens - 1


async def test_chat_role_chunk_is_not_streamed_output():
    n_tokens = 5
    value = await _execute([
        _role_chunk(),
        *[_token_chunk(i) for i in range(n_tokens)],
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert value.samples[0][1] == len("tok0 ")
    assert all(sample[1] > 0 for sample in value.samples)
    assert all(sample[2] != 0 for sample in value.samples)


async def test_chat_midstream_content_free_chunk_adds_no_interval():
    n_tokens = 3
    value = await _execute([
        _role_chunk(),
        _token_chunk(0),
        _token_chunk(1),
        _empty_chunk(),
        _chunk({"reasoning": ""}),
        _chunk({"reasoning_content": ""}),
        _chunk({"tool_calls": []}),
        _chunk({"function_call": {}}),
        _chunk({}, finish_reason="stop"),
        _token_chunk(2),
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert [sample[1] for sample in value.samples] == [len("tok0 "), len("tok1 "), len("tok2 ")]


async def test_chat_tokenless_stream_is_rejected():
    value = await _execute([
        _role_chunk(),
        _empty_chunk(),
        _chunk({"reasoning": ""}),
        _chunk({"tool_calls": []}),
        _usage_chunk(0),
        _DONE,
    ])
    assert value.status == "failed"
    assert value.error == "ProtocolError"
    assert len(value.samples) == 0
    item = replace(
        fact("tokenless", completion=0, status="failed"),
        response_samples=(),
        output_event_count=0,
    )
    assert tuple(itl_values(item)) == ()


async def test_chat_empty_string_token_is_counted():
    n_tokens = 3
    value = await _execute([
        _role_chunk(),
        _chunk({"content": ""}),
        _chunk({"content": "a"}),
        _chunk({"content": "b"}),
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert [sample[1] for sample in value.samples] == [0, 1, 1]
    assert value.output_chars == 2
    assert value.samples[0][0] <= value.samples[1][0] <= value.samples[2][0]


async def test_chat_empty_string_only_stream_is_success():
    n_tokens = 3
    value = await _execute([
        *[_chunk({"content": ""}) for _ in range(n_tokens)],
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert [sample[1] for sample in value.samples] == [0, 0, 0]
    assert value.output_chars == 0


async def test_chat_mixed_reasoning_and_empty_tool_call():
    """Content-free prefix, then reasoning, an empty-string token, and a real delta."""
    n_tokens = 5
    value = await _execute([
        _role_chunk(),
        _chunk({"reasoning": ""}),
        _chunk({"reasoning": "think"}),
        _chunk({"content": ""}),
        _chunk({"tool_calls": [{"index": 0, "function": {"name": "", "arguments": ""}}]}),
        _chunk({"reasoning_content": "more"}),
        _chunk({"content": "z"}),
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert [sample[1] for sample in value.samples] == [len("think"), 0, 0, len("more"), 1]
    assert value.samples[0][1] == len("think")


async def test_reasoning_fields_split_across_deltas_keep_events_and_chars():
    """reasoning and reasoning_content strings join across two JSON deltas each."""
    n_events = 4
    value = await _execute([
        _chunk({"reasoning": "你"}),
        _chunk({"reasoning": "好"}),
        _chunk({"reasoning_content": "思"}),
        _chunk({"reasoning_content": "考"}),
        _usage_chunk(n_events),
        _DONE,
    ], retain=True)
    _assert_itl(value, n_events)
    assert [sample[1] for sample in value.samples] == [1, 1, 1, 1]
    assert value.output_chars == 4
    assert json.loads(value.continuation)["reasoning_content"] == "你好思考"
    assert "\ufffd" not in value.continuation.decode()


async def test_tool_argument_shards_are_output_events_in_the_itl_pool():
    """Two non-empty argument deltas assemble, and ITL count is events minus one."""
    n_events = 2
    completion_tokens = 8
    first = '{"q":'
    second = '"hi"}'
    value = await _execute([
        _chunk({"tool_calls": [{
            "index": 0,
            "id": "call-1",
            "type": "function",
            "function": {"name": "lookup", "arguments": first},
        }]}),
        _chunk({"tool_calls": [{
            "index": 0,
            "function": {"arguments": second},
        }]}),
        _usage_chunk(completion_tokens),
        _DONE,
    ], retain=True)
    assert value.status == "succeeded", value.error
    assert value.usage["completion_tokens"] == completion_tokens
    assert len(value.samples) == n_events
    assert [sample[1] for sample in value.samples] == [len("lookup") + len(first), len(second)]
    assert value.output_chars == len("lookup") + len(first) + len(second)
    message = json.loads(value.continuation)
    assert message["tool_calls"][0]["function"]["name"] == "lookup"
    assert message["tool_calls"][0]["function"]["arguments"] == '{"q":"hi"}'
    item = replace(
        fact("tool-shards", completion=completion_tokens),
        response_samples=tuple(tuple(sample) for sample in value.samples),
        output_event_count=n_events,
        output_chars=value.output_chars,
        request_ns=value.started_ns,
        first_ns=value.samples[0][0],
        last_ns=value.samples[-1][0],
        response_completed_ns=value.completed_ns,
    )
    assert len(tuple(itl_values(item))) == n_events - 1
