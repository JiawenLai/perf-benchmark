from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, TypeAlias

from perf_benchmark.core.models import ChatInput
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import HttpRequest, HttpResponseChunk


class ProtocolDecodeError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class OpenAIChatTarget:
    base_url: str
    model: str
    api_key: str = ""
    endpoint: str = "/v1/chat/completions"
    stream: bool = True
    extra_headers: Mapping[str, str] = field(default_factory=dict)
    extra_body: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FirstOutputReceived:
    offset_ns: int


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str
    offset_ns: int
    kind: str = "text"


@dataclass(frozen=True, slots=True)
class ToolCallDelta:
    index: int
    name: str
    arguments: str
    offset_ns: int


@dataclass(frozen=True, slots=True)
class UsageReceived:
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    offset_ns: int


@dataclass(frozen=True, slots=True)
class ResponseCompleted:
    offset_ns: int


ResponseEvent: TypeAlias = (
    FirstOutputReceived | TextDelta | ToolCallDelta | UsageReceived | ResponseCompleted
)


class OpenAIChatEncoder:
    _RESERVED_BODY = {"model", "messages", "tools", "tool_choice", "stream", "stream_options"}

    def encode(self, spec: RequestSpec, target: OpenAIChatTarget) -> HttpRequest:
        if not isinstance(spec.input, ChatInput):
            raise TypeError("OpenAI chat requires ChatInput")
        if any(key.lower() == "authorization" for key in target.extra_headers):
            raise ValueError("extra headers must not override Authorization")
        conflicting = self._RESERVED_BODY.intersection(target.extra_body)
        if conflicting:
            raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")

        body: dict[str, Any] = {
            "model": target.model,
            "messages": [
                {"role": message.role, "content": _plain(message.content)}
                for message in spec.input.messages
            ],
            "stream": target.stream,
        }
        if spec.max_output_tokens is not None:
            body["max_tokens"] = spec.max_output_tokens
        if target.stream:
            body["stream_options"] = {"include_usage": True}
        if spec.input.tools:
            body["tools"] = _plain(spec.input.tools)
        if spec.input.tool_choice is not None:
            body["tool_choice"] = _plain(spec.input.tool_choice)
        body.update(target.extra_body)

        headers = {
            "Authorization": f"Bearer {target.api_key}",
            "Content-Type": "application/json",
            **target.extra_headers,
        }
        url = f"{target.base_url.rstrip('/')}/{target.endpoint.lstrip('/')}"
        return HttpRequest(url=url, headers=headers, json_body=body)


class OpenAIChatDecoder:
    def __init__(self, *, stream: bool) -> None:
        self.stream = stream
        self._buffer = bytearray()
        self._seen_output = False
        self._completed = False

    def feed(self, chunk: HttpResponseChunk) -> list[ResponseEvent]:
        if self._completed:
            raise ProtocolDecodeError("response already completed")
        self._buffer.extend(chunk.data)
        if not self.stream:
            return []

        events: list[ResponseEvent] = []
        normalized = bytes(self._buffer).replace(b"\r\n", b"\n")
        frames = normalized.split(b"\n\n")
        self._buffer = bytearray(frames.pop())
        for frame in frames:
            payload_lines = []
            for raw_line in frame.splitlines():
                line = raw_line.strip()
                if not line or line.startswith(b":"):
                    continue
                if line.startswith(b"data:"):
                    payload_lines.append(line.removeprefix(b"data:").strip())
            if not payload_lines:
                continue
            payload = b"\n".join(payload_lines)
            if payload == b"[DONE]":
                self._completed = True
                events.append(ResponseCompleted(chunk.received_offset_ns))
                continue
            try:
                data = json.loads(payload)
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                raise ProtocolDecodeError(f"invalid JSON in SSE data: {error}") from error
            events.extend(self._decode_object(data, chunk.received_offset_ns))
        return events

    def finish(self, offset_ns: int) -> list[ResponseEvent]:
        if self.stream:
            if self._buffer.strip():
                raise ProtocolDecodeError("incomplete SSE frame at end of response")
            if not self._completed:
                raise ProtocolDecodeError("stream ended without [DONE] marker")
            return []

        try:
            data = json.loads(self._buffer)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ProtocolDecodeError(f"invalid JSON response: {error}") from error
        events = self._decode_non_stream(data, offset_ns)
        self._completed = True
        return events

    def _decode_object(self, data: Mapping[str, Any], offset_ns: int) -> list[ResponseEvent]:
        events: list[ResponseEvent] = []
        usage = data.get("usage")
        if isinstance(usage, Mapping):
            details = usage.get("prompt_tokens_details") or {}
            events.append(
                UsageReceived(
                    int(usage.get("prompt_tokens", 0)),
                    int(usage.get("completion_tokens", 0)),
                    int(details.get("cached_tokens", 0)),
                    offset_ns,
                )
            )

        choices = data.get("choices") or []
        if not choices:
            return events
        delta = choices[0].get("delta") or {}
        reasoning = delta.get("reasoning_content")
        content = delta.get("content")
        tool_calls = delta.get("tool_calls") or []
        has_output = reasoning is not None or content is not None or bool(tool_calls)
        if has_output and not self._seen_output:
            self._seen_output = True
            events.insert(0, FirstOutputReceived(offset_ns))
        if reasoning is not None:
            events.append(TextDelta(str(reasoning), offset_ns, kind="reasoning"))
        if content is not None:
            events.append(TextDelta(str(content), offset_ns))
        for tool_call in tool_calls:
            function = tool_call.get("function") or {}
            events.append(
                ToolCallDelta(
                    int(tool_call.get("index", 0)),
                    str(function.get("name", "")),
                    str(function.get("arguments", "")),
                    offset_ns,
                )
            )
        return events

    def _decode_non_stream(
        self, data: Mapping[str, Any], offset_ns: int
    ) -> list[ResponseEvent]:
        choices = data.get("choices") or []
        if not choices:
            raise ProtocolDecodeError("non-stream response has no choices")
        message = choices[0].get("message") or {}
        content = message.get("content")
        events: list[ResponseEvent] = []
        if content is not None:
            events.extend([FirstOutputReceived(offset_ns), TextDelta(str(content), offset_ns)])
        usage = data.get("usage") or {}
        details = usage.get("prompt_tokens_details") or {}
        events.append(
            UsageReceived(
                int(usage.get("prompt_tokens", 0)),
                int(usage.get("completion_tokens", 0)),
                int(details.get("cached_tokens", 0)),
                offset_ns,
            )
        )
        events.append(ResponseCompleted(offset_ns))
        return events


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value

