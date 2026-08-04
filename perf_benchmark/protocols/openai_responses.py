import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from perf_benchmark.core.errors import SSEFramingError
from perf_benchmark.core.models import ChatInput
from perf_benchmark.core.runtime import RequestSpec, ResponseCompleted, ResponseFirstOutput, TextDelta, ToolCallDelta, UsageReceived
from perf_benchmark.protocols.http import HttpRequest, HttpResponseChunk, ProtocolDecodeError, json_request
from perf_benchmark.protocols.openai_chat import OpenAIChatClient, OpenAIChatTarget, _plain
from perf_benchmark.protocols.sse import SSEFramer


@dataclass(frozen=True, slots=True)
class OpenAIResponsesTarget(OpenAIChatTarget):
    endpoint: str = "/v1/responses"


class OpenAIResponsesEncoder:
    _RESERVED = {"model", "input", "stream", "max_output_tokens", "tools"}

    def encode(self, spec: RequestSpec, target: OpenAIResponsesTarget) -> HttpRequest:
        if not isinstance(spec.input, ChatInput):
            raise TypeError("OpenAI Responses requires ChatInput")
        body: dict[str, Any] = {"model": target.model, "input": [{"role": m.role, "content": _plain(m.content), **_plain(m.extra)} for m in spec.input.messages], "stream": target.stream}
        if spec.max_output_tokens is not None:
            body["max_output_tokens"] = spec.max_output_tokens
        if spec.input.tools:
            body["tools"] = _plain(spec.input.tools)
        return json_request(target, body, self._RESERVED)


class OpenAIResponsesDecoder:
    def __init__(self, *, stream: bool) -> None:
        self.stream, self._framer, self._buffer = stream, SSEFramer(), bytearray()
        self._seen_output = self._completed = False

    def feed(self, chunk: HttpResponseChunk) -> list[object]:
        if self._completed:
            raise ProtocolDecodeError("response already completed")
        if not self.stream:
            self._buffer.extend(chunk.data)
            return []
        events: list[object] = []
        for frame in self._framer.feed(chunk):
            if frame.data:
                events.extend(self._event(self._json(frame.data), frame.event, frame.received_offset_ns))
        return events

    def finish(self, offset_ns: int) -> list[object]:
        if self.stream:
            try:
                self._framer.finish(offset_ns)
            except SSEFramingError as error:
                raise ProtocolDecodeError("incomplete Responses SSE frame at end of response", cause=error) from error
            if not self._completed:
                raise ProtocolDecodeError("Responses stream ended without response.completed")
            return []
        events = self._response(self._json(bytes(self._buffer), "JSON"), offset_ns)
        self._completed = True
        return [*events, ResponseCompleted(offset_ns)]

    def _json(self, payload: bytes, label: str = "SSE") -> Mapping[str, Any]:
        try:
            data = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ProtocolDecodeError(f"invalid Responses {label}: {error}") from error
        if not isinstance(data, Mapping):
            raise ProtocolDecodeError(f"Responses {label} data must contain an object")
        return data

    def _event(self, data: Mapping[str, Any], event: str | None, offset: int) -> list[object]:
        data = {**data, "type": event} if event and "type" not in data else data
        kind = data.get("type")
        if kind in {"response.failed", "response.incomplete"}:
            detail = data.get("response") or {}
            detail = detail.get("error") or detail.get("incomplete_details") or {}
            raise ProtocolDecodeError(f"Responses API {kind}: {detail.get('message') or detail.get('reason') or kind}")
        if kind == "response.completed":
            self._completed = True
            return [*_usage((data.get("response") or {}).get("usage"), offset), ResponseCompleted(offset)]
        if kind == "response.function_call_arguments.delta":
            return self._tool(data, offset)
        if kind in {"response.output_text.delta", "response.reasoning_text.delta"}:
            return self._text(data, offset, kind.endswith("reasoning_text.delta"))
        return []

    def _text(self, data: Mapping[str, Any], offset: int, reasoning: bool) -> list[object]:
        return [*self._first(offset), TextDelta(str(data.get("delta", "")), offset, kind="reasoning" if reasoning else "text")]

    def _tool(self, data: Mapping[str, Any], offset: int) -> list[object]:
        return [*self._first(offset), ToolCallDelta(int(data.get("output_index", 0)), str(data.get("name", "")), str(data.get("delta", data.get("arguments", ""))), offset)]

    def _response(self, data: Mapping[str, Any], offset: int) -> list[object]:
        status = data.get("status")
        if status in {"failed", "incomplete"}:
            detail = data.get("error") or data.get("incomplete_details") or {}
            raise ProtocolDecodeError(f"Responses API {status}: {detail.get('message') or detail.get('reason') or 'unknown error'}")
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
        return [*events, *_usage(data.get("usage"), offset)]

    def _first(self, offset: int) -> list[object]:
        if self._seen_output:
            return []
        self._seen_output = True
        return [ResponseFirstOutput(offset)]


def _usage(value: object, offset: int) -> list[UsageReceived]:
    if not isinstance(value, Mapping):
        return []
    details = value.get("input_tokens_details") or {}
    return [UsageReceived(int(value.get("input_tokens", 0)), int(value.get("output_tokens", 0)), int(details.get("cached_tokens", 0)), offset)]


class OpenAIResponsesClient(OpenAIChatClient):
    encoder_type, decoder_type = OpenAIResponsesEncoder, OpenAIResponsesDecoder
