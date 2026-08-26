from __future__ import annotations

import json

import pytest

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import (
    RequestSpec,
    ResponseCompleted,
    ResponseFirstOutput,
    TextDelta,
    ToolCallDelta,
    UsageReceived,
)
from perf_benchmark.core.errors import SSEFramingError
from perf_benchmark.protocols.http import HttpResponseChunk, ProtocolDecodeError
from perf_benchmark.plugins.protocol.openai_responses.runtime import (
    OpenAIResponsesDecoder,
    OpenAIResponsesEncoder,
    OpenAIResponsesTarget,
)


def _spec() -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id="request",
        attempt_id="attempt",
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=ChatInput((Message("user", "hello"),)),
        max_output_tokens=16,
    )


def test_responses_encoder_uses_typed_input_and_output_limit() -> None:
    request = OpenAIResponsesEncoder().encode(
        _spec(),
        OpenAIResponsesTarget(
            base_url="http://localhost:8000/",
            model="m",
            stream=True,
            extra_body={"temperature": 0.2},
        ),
    )

    assert request.url == "http://localhost:8000/v1/responses"
    assert request.json_body == {
        "model": "m",
        "input": [{"role": "user", "content": "hello"}],
        "stream": True,
        "max_output_tokens": 16,
        "temperature": 0.2,
    }


def test_responses_stream_handles_split_utf8_text_usage_cache_and_completion() -> None:
    decoder = OpenAIResponsesDecoder(stream=True)
    text = json.dumps(
        {"type": "response.output_text.delta", "delta": "你好"},
        ensure_ascii=False,
    ).encode()
    completed = json.dumps(
        {
            "type": "response.completed",
            "response": {
                "usage": {
                    "input_tokens": 5,
                    "output_tokens": 2,
                    "input_tokens_details": {"cached_tokens": 3},
                }
            },
        }
    ).encode()

    split = len(text) - 2
    events = decoder.feed(HttpResponseChunk(b"data: " + text[:split], 10))
    events += decoder.feed(HttpResponseChunk(text[split:] + b"\r\n\r\n", 20))
    events += decoder.feed(HttpResponseChunk(b"data: " + completed + b"\n\n", 30))

    assert events == [
        ResponseFirstOutput(20),
        TextDelta("你好", 20),
        UsageReceived(5, 2, 3, 30),
        ResponseCompleted(30),
    ]
    assert decoder.finish(31) == []


def test_responses_non_stream_extracts_output_and_usage() -> None:
    decoder = OpenAIResponsesDecoder(stream=False)
    decoder.feed(
        HttpResponseChunk(
            json.dumps(
                {
                    "status": "completed",
                    "output": [
                        {"type": "message", "content": [
                            {"type": "output_text", "text": "answer"}
                        ]}
                    ],
                    "usage": {"input_tokens": 2, "output_tokens": 1},
                }
            ).encode(),
            10,
        )
    )

    assert decoder.finish(20) == [
        ResponseFirstOutput(20),
        TextDelta("answer", 20),
        UsageReceived(2, 1, 0, 20),
        ResponseCompleted(20),
    ]


def test_responses_stream_requires_protocol_completion() -> None:
    decoder = OpenAIResponsesDecoder(stream=True)
    decoder.feed(
        HttpResponseChunk(
            b'data: {"type":"response.output_text.delta","delta":"x"}\n\n',
            10,
        )
    )

    with pytest.raises(ProtocolDecodeError, match="without response.completed"):
        decoder.finish(20)


def test_responses_stream_uses_sse_event_name_and_preserves_all_output_kinds() -> None:
    decoder = OpenAIResponsesDecoder(stream=True)

    events = decoder.feed(
        HttpResponseChunk(
            b'event: response.reasoning_text.delta\ndata: {"delta":"plan"}\n\n'
            b'event: response.function_call_arguments.delta\n'
            b'data: {"output_index":2,"name":"lookup","delta":"{\\"id\\":"}\n\n'
            b'event: response.completed\ndata: {"response":{"usage":'
            b'{"input_tokens":3,"output_tokens":2}}}\n\n',
            41,
        )
    )

    assert events == [
        ResponseFirstOutput(41),
        TextDelta("plan", 41, kind="reasoning"),
        ToolCallDelta(2, "lookup", '{"id":', 41),
        UsageReceived(3, 2, 0, 41),
        ResponseCompleted(41),
    ]
    assert decoder.finish(42) == []


@pytest.mark.parametrize("terminal", ["response.failed", "response.incomplete"])
def test_responses_stream_rejects_failure_terminal_events(terminal: str) -> None:
    decoder = OpenAIResponsesDecoder(stream=True)

    with pytest.raises(ProtocolDecodeError, match=terminal) as raised:
        decoder.feed(
            HttpResponseChunk(
                f'event: {terminal}\ndata: '
                '{"response":{"error":{"message":"unavailable"}}}\n\n'.encode(),
                10,
            )
        )
    assert "unavailable" not in str(raised.value)


def test_responses_adapter_preserves_decode_error_for_incomplete_framing() -> None:
    decoder = OpenAIResponsesDecoder(stream=True)
    decoder.feed(HttpResponseChunk(b"data: partial", 1))

    with pytest.raises(ProtocolDecodeError) as raised:
        decoder.finish(2)

    assert isinstance(raised.value.__cause__, SSEFramingError)
