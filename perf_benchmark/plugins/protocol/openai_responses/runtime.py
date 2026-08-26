"""Protocol Plugin runtime for OpenAI Responses requests."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from perf_benchmark.core.models import ChatInput
from perf_benchmark.core.runtime import RequestSpec, ResponseCompleted, TextDelta, ToolCallDelta, UsageReceived
from perf_benchmark.protocols.http import HttpRequest, ProtocolDecodeError, json_request
from perf_benchmark.plugins.protocol.common.chat_runtime import (
    OpenAIChatClient,
    OpenAIChatDecoder,
    OpenAIChatTarget,
    _plain,
)
from perf_benchmark.protocols.media import openai_responses_content


@dataclass(frozen=True, slots=True)
class OpenAIResponsesTarget(OpenAIChatTarget):
    endpoint: str = "/v1/responses"


class OpenAIResponsesEncoder:
    _RESERVED = {"model", "input", "stream", "max_output_tokens", "tools"}

    @staticmethod
    def validate_input(value: ChatInput) -> None:
        from perf_benchmark.plugins.protocol.common.chat_runtime import OpenAIChatEncoder

        OpenAIChatEncoder.validate_input(value)
        if value.tool_choice is not None:
            raise ValueError("OpenAI Responses does not support selected tool_choice")
        if any("tool_calls" in message.extra for message in value.messages):
            raise ValueError("OpenAI Responses does not support selected tool_calls")
        if any(message.role == "tool" or "tool_call_id" in message.extra for message in value.messages):
            raise ValueError("OpenAI Responses does not support selected tool_results")

    def encode(self, spec: RequestSpec, target: OpenAIResponsesTarget) -> HttpRequest:
        self.validate_input(spec.input)
        body: dict[str, Any] = {
            "model": target.model,
            "input": [
                {
                    "role": message.role,
                    "content": openai_responses_content(message.content),
                    **_plain(message.extra),
                }
                for message in spec.input.messages
            ],
            "stream": target.stream,
        }
        if spec.max_output_tokens is not None:
            body["max_output_tokens"] = spec.max_output_tokens
        if spec.input.tools:
            body["tools"] = _plain(spec.input.tools)
        return json_request(target, body, self._RESERVED)


class OpenAIResponsesDecoder(OpenAIChatDecoder):
    terminal_event = terminal_data = None
    incomplete_message, missing_terminal_message = (
        "incomplete Responses SSE frame at end of response",
        "Responses stream ended without response.completed",
    )
    stream_json_label, response_json_label = "Responses SSE data", "Responses JSON data"

    def _decode_frame(
        self, data: Mapping[str, Any], event: str | None, offset: int
    ) -> list[object]:
        kind = data.get("type", event)
        if kind in {"response.failed", "response.incomplete"}:
            raise ProtocolDecodeError(f"Responses API terminal status: {kind}")
        if kind == "response.completed":
            self._completed = True
            return [*_usage((data.get("response") or {}).get("usage"), offset), ResponseCompleted(offset)]
        if kind == "response.function_call_arguments.delta":
            return self._tool(data, offset)
        if kind in {"response.output_text.delta", "response.reasoning_text.delta"}:
            return self._text(data, offset, kind.endswith("reasoning_text.delta"))
        return []

    def _text(self, data: Mapping[str, Any], offset: int, reasoning: bool) -> list[object]:
        text = str(data.get("delta", ""))
        if not text:
            return []
        return [*self._first(offset), TextDelta(text, offset, kind="reasoning" if reasoning else "text")]

    def _tool(self, data: Mapping[str, Any], offset: int) -> list[object]:
        name = str(data.get("name", ""))
        arguments = str(data.get("delta", data.get("arguments", "")))
        if not name and not arguments:
            return []
        return [*self._first(offset), ToolCallDelta(int(data.get("output_index", 0)), name, arguments, offset)]

    def _decode_non_stream(
        self, data: Mapping[str, Any], offset: int
    ) -> list[object]:
        status = data.get("status")
        if status in {"failed", "incomplete"}:
            raise ProtocolDecodeError(f"Responses API terminal status: {status}")
        events: list[object] = []
        for item in data.get("output") or ():
            if not isinstance(item, Mapping):
                continue
            if item.get("type") == "message":
                for content in item.get("content") or ():
                    if isinstance(content, Mapping) and content.get("type") == "output_text":
                        events.extend(self._text({"delta": content.get("text", "")}, offset, False))
            elif item.get("type") == "function_call":
                events.extend(self._tool({"name": item.get("name", ""), "arguments": item.get("arguments", "")}, offset))
        return [*events, *_usage(data.get("usage"), offset), ResponseCompleted(offset)]


def _usage(value: object, offset: int) -> list[UsageReceived]:
    if not isinstance(value, Mapping):
        return []
    details = value.get("input_tokens_details") or {}
    return [UsageReceived(int(value.get("input_tokens", 0)), int(value.get("output_tokens", 0)), int(details.get("cached_tokens", 0)), offset)]


class OpenAIResponsesClient(OpenAIChatClient):
    encoder_type, decoder_type = OpenAIResponsesEncoder, OpenAIResponsesDecoder
