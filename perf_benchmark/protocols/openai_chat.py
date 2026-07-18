from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from perf_benchmark.core.media import inline_local_image
from perf_benchmark.core.models import ChatInput
from perf_benchmark.core.runtime import (
    FirstOutputReceived,
    RequestOutcome,
    RequestResult,
    RequestSpec,
    ResponseCompleted,
    ResponseEvent,
    TextDelta,
    ToolCallDelta,
    UsageReceived,
)
from perf_benchmark.protocols.http import (
    HttpRequest,
    HttpResponseChunk,
    ProtocolDecodeError,
    json_request,
)
from perf_benchmark.protocols.client import TimedHttpClient


@dataclass(frozen=True, slots=True)
class OpenAIChatTarget:
    base_url: str
    model: str
    api_key: str = ""
    endpoint: str = "/v1/chat/completions"
    stream: bool = True
    request_id_header: str | None = None
    extra_headers: Mapping[str, str] = field(default_factory=dict)
    extra_body: Mapping[str, Any] = field(default_factory=dict)


class OpenAIChatEncoder:
    _RESERVED_BODY = {"model", "messages", "tools", "tool_choice", "stream", "stream_options"}

    def encode(self, spec: RequestSpec, target: OpenAIChatTarget) -> HttpRequest:
        if not isinstance(spec.input, ChatInput):
            raise TypeError("OpenAI chat requires ChatInput")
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
        return json_request(
            target, body, self._RESERVED_BODY, request_id=spec.request_id
        )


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
            terminal_event = False
            for raw_line in frame.splitlines():
                line = raw_line.strip()
                if not line or line.startswith(b":"):
                    continue
                if line.startswith(b"event:"):
                    terminal_event = line.removeprefix(b"event:").strip() == b"done"
                if line.startswith(b"data:"):
                    payload_lines.append(line.removeprefix(b"data:").strip())
            if terminal_event:
                self._completed = True
                events.append(ResponseCompleted(chunk.received_offset_ns))
                continue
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
        _raise_embedded_failure(data)
        events: list[ResponseEvent] = _usage_events(data, offset_ns)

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

    def _decode_non_stream(self, data: Mapping[str, Any], offset_ns: int) -> list[ResponseEvent]:
        _raise_embedded_failure(data)
        choices = data.get("choices") or []
        if not choices:
            raise ProtocolDecodeError("non-stream response has no choices")
        message = choices[0].get("message") or {}
        content = message.get("content")
        events: list[ResponseEvent] = []
        if content is not None:
            events.extend([FirstOutputReceived(offset_ns), TextDelta(str(content), offset_ns)])
        events.extend(_usage_events(data, offset_ns, required=True))
        events.append(ResponseCompleted(offset_ns))
        return events


def _raise_embedded_failure(data: Mapping[str, Any]) -> None:
    status = data.get("status")
    if not isinstance(status, Mapping):
        return
    code = status.get("code")
    if code in (None, 0, 200, "0", "200"):
        return
    message = status.get("message") or status.get("msg") or "backend failure"
    raise ProtocolDecodeError(f"embedded backend status {code}: {message}")


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        result = {str(key): _plain(item) for key, item in value.items()}
        inline_local_image(result)
        return result
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


class OpenAIChatClient(TimedHttpClient):
    encoder_type = OpenAIChatEncoder
    decoder_type = OpenAIChatDecoder

    def __init__(
        self,
        target: OpenAIChatTarget,
        *,
        timeout_s: float = 6 * 60 * 60,
        max_connections: int = 0,
        monotonic_ns=time.monotonic_ns,
    ) -> None:
        self.target = target
        self.encoder = self.encoder_type()
        super().__init__(
            timeout_s=timeout_s,
            max_connections=max_connections,
            monotonic_ns=monotonic_ns,
        )

    async def execute(self, spec: RequestSpec, observer) -> RequestResult:
        started = self._offset()
        request = self.encoder.encode(spec, self.target)
        decoder = self.decoder_type(stream=self.target.stream)
        state = _ResponseState(completed=started)
        http_status: int | None = None
        try:
            async with self.transport.send(request) as response:
                http_status = response.status
                if error_result := await self._http_error_result(spec, started, response):
                    return error_result
                async for data in response.iter_bytes():
                    offset = self._offset()
                    state.consume(decoder.feed(HttpResponseChunk(data, offset)), observer)
                offset = self._offset()
                state.consume(decoder.finish(offset), observer)
                if state.completed == started:
                    state.completed = offset
        except Exception as error:
            return self._exception_result(spec, started, http_status, error)

        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=started,
            started_offset_ns=started,
            first_output_offset_ns=state.first_output,
            completed_offset_ns=state.completed,
            token_offsets_ns=tuple(state.token_offsets),
            prompt_tokens=state.prompt_tokens,
            completion_tokens=state.completion_tokens,
            cached_tokens=state.cached_tokens,
            http_status=http_status,
            generated_text="".join(state.generated),
        )


@dataclass(slots=True)
class _ResponseState:
    completed: int
    first_output: int | None = None
    token_offsets: list[int] = field(default_factory=list)
    generated: list[str] = field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_tokens: int | None = None

    def consume(self, events: list[ResponseEvent], observer) -> None:
        for event in events:
            if isinstance(event, FirstOutputReceived):
                self.first_output = event.offset_ns
                observer.on_first_output(event.offset_ns)
            elif isinstance(event, (TextDelta, ToolCallDelta)):
                text = event.text if isinstance(event, TextDelta) else event.name + event.arguments
                self.generated.append(text)
                self.token_offsets.append(event.offset_ns)
                observer.on_token(event.offset_ns)
            elif isinstance(event, UsageReceived):
                self.prompt_tokens = event.prompt_tokens
                self.completion_tokens = event.completion_tokens
                self.cached_tokens = event.cached_tokens
            elif isinstance(event, ResponseCompleted):
                self.completed = event.offset_ns


def _usage_events(
    data: Mapping[str, Any], offset_ns: int, *, required: bool = False
) -> list[UsageReceived]:
    usage = data.get("usage")
    if not isinstance(usage, Mapping):
        usage = {} if required else None
    if usage is None:
        return []
    details = usage.get("prompt_tokens_details") or {}
    return [
        UsageReceived(
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
            int(details.get("cached_tokens", 0)),
            offset_ns,
        )
    ]
