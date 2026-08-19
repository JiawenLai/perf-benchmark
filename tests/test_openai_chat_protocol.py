from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import (
    HttpResponseChunk,
    apply_request_middlewares,
    build_request_middlewares,
)
from perf_benchmark.protocols.openai_chat import (
    FirstOutputReceived,
    OpenAIChatDecoder,
    OpenAIChatEncoder,
    OpenAIChatTarget,
    ProtocolDecodeError,
    ResponseCompleted,
    TextDelta,
    ToolCallDelta,
    UsageReceived,
)

_FIXTURES = Path(__file__).parent / "fixtures/openai_chat"


def _spec(chat_input: ChatInput | None = None) -> RequestSpec:
    return RequestSpec(
        run_id="run-1",
        trial_id="trial-1",
        request_id="request-1",
        attempt_id="attempt-1",
        source_request_id="source-1",
        session_id=None,
        turn_id=None,
        input=chat_input or ChatInput(messages=(Message("user", "hello"),)),
        max_output_tokens=32,
    )


def _sse(data: object) -> bytes:
    return f"data: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


def test_encoder_builds_openai_chat_request() -> None:
    spec = _spec(
        ChatInput(
            messages=(Message("system", "be precise"), Message("user", "hello")),
            tools=({"type": "function", "function": {"name": "lookup"}},),
            tool_choice="auto",
        )
    )
    target = OpenAIChatTarget(
        base_url="http://127.0.0.1:8000/",
        endpoint="/v1/chat/completions",
        model="model-a",
        api_key="secret",
        stream=True,
        extra_headers={"X-Trace": "trace-1"},
        extra_body={"temperature": 0.2},
    )

    request = OpenAIChatEncoder().encode(spec, target)

    assert request.url == "http://127.0.0.1:8000/v1/chat/completions"
    assert request.headers == {}
    assert request.timeout_s is None
    assert request.json_body["model"] == "model-a"
    assert request.json_body["messages"][1] == {"role": "user", "content": "hello"}
    assert request.json_body["tools"][0]["function"]["name"] == "lookup"
    assert request.json_body["tool_choice"] == "auto"
    assert request.json_body["max_tokens"] == 32
    assert request.json_body["stream_options"] == {"include_usage": True}
    assert request.json_body["temperature"] == 0.2


def test_custom_authorization_is_used_only_without_a_managed_api_key() -> None:
    target = OpenAIChatTarget(
        base_url="http://localhost:8000",
        model="m",
        extra_headers={"Authorization": "other"},
    )

    request = OpenAIChatEncoder().encode(_spec(), target)
    unmanaged = apply_request_middlewares(
        request, _spec(), build_request_middlewares(target, 10)
    )
    managed = apply_request_middlewares(
        request, _spec(), build_request_middlewares(target, 10, api_key="secret")
    )

    assert unmanaged.headers["Authorization"] == "other"
    assert managed.headers["Authorization"] == "Bearer secret"
    assert tuple(name.lower() for name in managed.headers).count("authorization") == 1


def test_stream_decoder_handles_fragmented_sse_and_usage() -> None:
    decoder = OpenAIChatDecoder(stream=True)
    event_bytes = _sse({"choices": [{"delta": {"content": "hello"}}]})

    assert decoder.feed(HttpResponseChunk(event_bytes[:9], 100)) == []
    events = decoder.feed(HttpResponseChunk(event_bytes[9:], 120))
    usage = decoder.feed(
        HttpResponseChunk(
            _sse(
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 7,
                        "completion_tokens": 2,
                        "prompt_tokens_details": {"cached_tokens": 3},
                    },
                }
            ),
            140,
        )
    )
    completed = decoder.feed(HttpResponseChunk(b"data: [DONE]\n\n", 150))

    assert events == [FirstOutputReceived(120), TextDelta("hello", 120)]
    assert usage == [UsageReceived(7, 2, 3, 140)]
    assert completed == [ResponseCompleted(150)]


def test_stream_decoder_handles_usage_in_final_choice_chunk() -> None:
    decoder = OpenAIChatDecoder(stream=True)

    events = decoder.feed(
        HttpResponseChunk(
            _sse(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "?", "reasoning_content": None},
                            "finish_reason": None,
                        }
                    ]
                }
            ),
            100,
        )
    )
    events += decoder.feed(
        HttpResponseChunk(
            _sse(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "", "reasoning_content": None},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 91,
                        "completion_tokens": 45,
                        "total_tokens": 136,
                        "prompt_tokens_details": {"cached_tokens": 0},
                        "completion_tokens_details": {"reasoning_tokens": 35},
                    },
                }
            ),
            110,
        )
    )
    events += decoder.feed(HttpResponseChunk(b"data: [DONE]\n\n", 120))

    assert events == [
        FirstOutputReceived(100),
        TextDelta("?", 100),
        UsageReceived(91, 45, 0, 110),
        ResponseCompleted(120),
    ]
    assert decoder.finish(130) == []


def test_stream_decoder_ignores_empty_text_deltas_before_real_output() -> None:
    decoder = OpenAIChatDecoder(stream=True)

    empty = decoder.feed(
        HttpResponseChunk(
            _sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "content": "",
                                "reasoning_content": "",
                            }
                        }
                    ]
                }
            ),
            100,
        )
    )
    output = decoder.feed(
        HttpResponseChunk(
            _sse({"choices": [{"delta": {"content": "answer"}}]}),
            110,
        )
    )

    assert empty == []
    assert output == [FirstOutputReceived(110), TextDelta("answer", 110)]


def test_stream_decoder_handles_usage_after_choice_only_stop_chunk() -> None:
    decoder = OpenAIChatDecoder(stream=True)

    events = decoder.feed(
        HttpResponseChunk(
            _sse(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"reasoning_content": None},
                            "finish_reason": "stop",
                            "matched_stop": 248046,
                        }
                    ]
                }
            ),
            100,
        )
    )
    events += decoder.feed(
        HttpResponseChunk(
            _sse(
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 12,
                        "completion_tokens": 337,
                        "total_tokens": 349,
                        "prompt_tokens_details": None,
                        "reasoning_tokens": 0,
                    },
                }
            ),
            110,
        )
    )
    events += decoder.feed(HttpResponseChunk(b"data: [DONE]\n\n", 120))

    assert events == [
        UsageReceived(12, 337, 0, 110),
        ResponseCompleted(120),
    ]
    assert decoder.finish(130) == []


def test_recorded_stream_fixture_covers_all_output_shapes() -> None:
    decoder = OpenAIChatDecoder(stream=True)
    events = []
    for offset, frame in enumerate(
        (_FIXTURES / "stream_mixed.sse").read_bytes().split(b"\n\n"), start=1
    ):
        if frame:
            events.extend(decoder.feed(HttpResponseChunk(frame + b"\n\n", offset)))

    assert events == [
        FirstOutputReceived(1),
        TextDelta("think", 1, kind="reasoning"),
        TextDelta("answer", 2),
        ToolCallDelta(0, "lookup", '{"id":1}', 3),
        UsageReceived(7, 2, 3, 4),
        ResponseCompleted(5),
    ]
    assert decoder.finish(6) == []


def test_reasoning_and_tool_call_each_count_as_output() -> None:
    decoder = OpenAIChatDecoder(stream=True)

    reasoning = decoder.feed(
        HttpResponseChunk(
            _sse({"choices": [{"delta": {"reasoning_content": "think"}}]}),
            10,
        )
    )
    tool = decoder.feed(
        HttpResponseChunk(
            _sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {
                                            "name": "lookup",
                                            "arguments": '{"id":',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                }
            ),
            20,
        )
    )

    assert reasoning == [FirstOutputReceived(10), TextDelta("think", 10, kind="reasoning")]
    assert tool == [ToolCallDelta(0, "lookup", '{"id":', 20)]


def test_non_stream_decoder_normalizes_json_response() -> None:
    decoder = OpenAIChatDecoder(stream=False)
    body = (_FIXTURES / "non_stream_success.json").read_bytes()

    events = decoder.feed(HttpResponseChunk(body, 50))
    events += decoder.finish(50)

    assert events == [
        FirstOutputReceived(50),
        TextDelta("answer", 50),
        UsageReceived(4, 1, 0, 50),
        ResponseCompleted(50),
    ]


def test_non_stream_decoder_keeps_empty_success_usage_without_output_events() -> None:
    decoder = OpenAIChatDecoder(stream=False)
    body = json.dumps(
        {
            "choices": [{"message": {"content": ""}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 0},
        }
    ).encode()

    events = decoder.feed(HttpResponseChunk(body, 50))
    events += decoder.finish(50)

    assert events == [UsageReceived(4, 0, 0, 50), ResponseCompleted(50)]


def test_decoder_rejects_malformed_protocol_data() -> None:
    decoder = OpenAIChatDecoder(stream=True)

    with pytest.raises(ProtocolDecodeError, match="invalid JSON"):
        decoder.feed(HttpResponseChunk(b"data: {not-json}\n\n", 1))


def test_recorded_error_fixture_is_rejected_offline() -> None:
    decoder = OpenAIChatDecoder(stream=True)

    with pytest.raises(ProtocolDecodeError, match="backend unavailable"):
        decoder.feed(HttpResponseChunk((_FIXTURES / "embedded_error.sse").read_bytes(), 1))


def test_stream_finish_requires_done_marker() -> None:
    decoder = OpenAIChatDecoder(stream=True)
    decoder.feed(HttpResponseChunk(_sse({"choices": [{"delta": {"content": "x"}}]}), 1))

    with pytest.raises(ProtocolDecodeError, match="DONE"):
        decoder.finish(2)
