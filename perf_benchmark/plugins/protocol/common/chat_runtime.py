"""Shared OpenAI-compatible chat HTTP runtime (packaging helper, not a Plugin)."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from perf_benchmark.protocols.media import openai_chat_content
from perf_benchmark.core.models import ChatInput
from perf_benchmark.core.runtime import (
    ResponseFirstOutput as FirstOutputReceived,
    RequestOutcome,
    RequestResult,
    RequestSpec,
    ResponseEventAccumulator,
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
from perf_benchmark.core.errors import SSEFramingError
from perf_benchmark.protocols.sse import SSEFramer
from perf_benchmark.core.runtime_adapter import RequestCancellationError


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
    _RESERVED_BODY = {
        "model", "messages", "tools", "tool_choice", "stream",
        "stream_options", "max_tokens",
    }

    @staticmethod
    def validate_input(value: ChatInput) -> None:
        if not isinstance(value, ChatInput):
            raise TypeError("OpenAI chat requires ChatInput")
        messages = value.messages
        if any(message.role not in {"system", "developer", "user", "assistant", "tool"} for message in messages):
            raise ValueError("unsupported chat message role")
        call_ids = set()
        for message in messages:
            calls = message.extra.get("tool_calls")
            if calls is not None:
                if message.role != "assistant" or not isinstance(calls, (list, tuple)) or any(not _function_call(call) for call in calls):
                    raise ValueError("tool_calls require an assistant role, array, and string ids")
                call_ids.update(call["id"] for call in calls)
            result_id = message.extra.get("tool_call_id")
            if message.role == "tool" and (not isinstance(result_id, str) or result_id not in call_ids):
                raise ValueError("tool_results require a preceding tool_call id")
            if message.role != "tool" and result_id is not None:
                raise ValueError("tool_call_id is valid only on a tool result")
        if any("function" not in tool or not _function_call(tool, identifier=False) for tool in value.tools):
            raise ValueError("tool definitions require a function name")
        choice = value.tool_choice
        if choice is not None and not (choice in {"auto", "none", "required"} if isinstance(choice, str) else isinstance(choice, Mapping) and choice.get("type") == "function" and _function_call(choice, identifier=False)):
            raise ValueError("tool_choice requires auto, none, required, or a named function")

    def encode(self, spec: RequestSpec, target: OpenAIChatTarget) -> HttpRequest:
        self.validate_input(spec.input)
        body: dict[str, Any] = {
            "model": target.model,
            "messages": [
                {
                    "role": message.role,
                    "content": openai_chat_content(message.content),
                    **_plain(message.extra),
                }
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
        return json_request(target, body, self._RESERVED_BODY)


class OpenAIChatDecoder:
    terminal_event, terminal_data = "done", b"[DONE]"
    incomplete_message, missing_terminal_message = (
        "incomplete SSE frame at end of response",
        "stream ended without [DONE] marker",
    )
    stream_json_label, response_json_label = "JSON in SSE data", "JSON response"

    def __init__(self, *, stream: bool) -> None:
        self.stream = stream
        self._framer = SSEFramer()
        self._buffer = bytearray()
        self._seen_output = False
        self._completed = False

    def feed(self, chunk: HttpResponseChunk) -> list[ResponseEvent]:
        if self._completed:
            raise ProtocolDecodeError("response already completed")
        if not self.stream:
            self._buffer.extend(chunk.data)
            return []

        events: list[ResponseEvent] = []
        for frame in self._framer.feed(chunk):
            if self._is_terminal(frame.event, frame.data):
                self._completed = True
                events.append(ResponseCompleted(frame.received_offset_ns))
                continue
            if not frame.data:
                continue
            data = self._load_json(frame.data, self.stream_json_label)
            events.extend(
                self._decode_frame(data, frame.event, frame.received_offset_ns)
            )
        return events

    def finish(self, offset_ns: int) -> list[ResponseEvent]:
        if self.stream:
            try:
                self._framer.finish(offset_ns)
            except SSEFramingError as error:
                raise ProtocolDecodeError(self.incomplete_message, cause=error) from error
            if not self._completed:
                raise ProtocolDecodeError(self.missing_terminal_message)
            return []

        data = self._load_json(bytes(self._buffer), self.response_json_label)
        events = self._decode_non_stream(data, offset_ns)
        self._completed = True
        return events

    def _is_terminal(self, event: str | None, data: bytes) -> bool:
        return self.terminal_data is not None and (
            event == self.terminal_event or data == self.terminal_data
        )

    @staticmethod
    def _load_json(payload: bytes, label: str) -> Mapping[str, Any]:
        try:
            data = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ProtocolDecodeError(f"invalid {label}: {error}") from error
        if not isinstance(data, Mapping):
            raise ProtocolDecodeError(f"{label} must contain an object")
        return data

    def _first(self, offset_ns: int) -> list[ResponseEvent]:
        if self._seen_output:
            return []
        self._seen_output = True
        return [FirstOutputReceived(offset_ns)]

    def _decode_frame(
        self, data: Mapping[str, Any], _event: str | None, offset_ns: int
    ) -> list[ResponseEvent]:
        return self._decode_object(data, offset_ns)

    def _decode_object(self, data: Mapping[str, Any], offset_ns: int) -> list[ResponseEvent]:
        _raise_embedded_failure(data)
        events: list[ResponseEvent] = _usage_events(data, offset_ns)

        choices = data.get("choices") or []
        if not choices:
            return events
        delta = choices[0].get("delta") or {}
        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
        content = delta.get("content")
        tool_calls = delta.get("tool_calls") or []
        has_tool_output = any(
            bool(str((tool_call.get("function") or {}).get("name", "")))
            or bool(str((tool_call.get("function") or {}).get("arguments", "")))
            for tool_call in tool_calls
            if isinstance(tool_call, Mapping)
        )
        has_output = bool(reasoning) or bool(content) or has_tool_output
        if has_output:
            events[:0] = self._first(offset_ns)
        if reasoning:
            events.append(TextDelta(str(reasoning), offset_ns, kind="reasoning"))
        if content:
            events.append(TextDelta(str(content), offset_ns))
        for tool_call in tool_calls:
            function = tool_call.get("function") or {}
            name = str(function.get("name", ""))
            arguments = str(function.get("arguments", ""))
            if name or arguments:
                events.append(ToolCallDelta(int(tool_call.get("index", 0)), name, arguments, offset_ns))
        return events

    def _decode_non_stream(self, data: Mapping[str, Any], offset_ns: int) -> list[ResponseEvent]:
        _raise_embedded_failure(data)
        choices = data.get("choices") or []
        if not choices:
            raise ProtocolDecodeError("non-stream response has no choices")
        message = choices[0].get("message") or {}
        content = message.get("content")
        output = (
            [FirstOutputReceived(offset_ns), TextDelta(str(content), offset_ns)]
            if content
            else []
        )
        return [*output, *_usage_events(data, offset_ns, required=True), ResponseCompleted(offset_ns)]


def _raise_embedded_failure(data: Mapping[str, Any]) -> None:
    status = data.get("status")
    if not isinstance(status, Mapping) or status.get("code") in (None, 0, 200, "0", "200"):
        return
    code = status["code"]
    message = status.get("message") or status.get("msg") or "backend failure"
    raise ProtocolDecodeError(f"embedded backend status {code}: {message}")


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        result = {str(key): _plain(item) for key, item in value.items()}
        return result
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


def _function_call(value: object, *, identifier: bool = True) -> bool:
    function = value.get("function") if isinstance(value, Mapping) else None
    return isinstance(value, Mapping) and (not identifier or isinstance(value.get("id"), str)) and (function is None or isinstance(function, Mapping) and isinstance(function.get("name"), str))

class OpenAIChatClient(TimedHttpClient):
    encoder_type = OpenAIChatEncoder
    decoder_type = OpenAIChatDecoder

    async def execute(self, spec: RequestSpec, observer) -> RequestResult:
        started = self._offset(spec.monotonic_origin_ns)
        request = self._prepare_request(self.encoder.encode(spec, self.target), spec)
        decoder = self.decoder_type(stream=self.target.stream)
        state = ResponseEventAccumulator(completed=started)
        http_status: int | None = None
        try:
            async with self.transport.send(
                request,
                attempt_id=spec.attempt_id,
                on_handoff=getattr(observer, "on_transport_handoff", None),
            ) as response:
                http_status = response.status
                if error_result := await self._http_error_result(spec, started, response):
                    return error_result
                async for data in response.content.iter_any():
                    if not data:
                        continue
                    offset = self._offset(spec.monotonic_origin_ns)
                    events = decoder.feed(HttpResponseChunk(data, offset))
                    completed = any(isinstance(event, ResponseCompleted) for event in events)
                    if completed:
                        self.mark_completed(spec.attempt_id)
                    state.consume(events, observer)
                    if completed:
                        break
                offset = self._offset(spec.monotonic_origin_ns)
                events = decoder.finish(offset)
                completed = any(isinstance(event, ResponseCompleted) for event in events)
                if completed:
                    self.mark_completed(spec.attempt_id)
                state.consume(events, observer)
                if state.completed == started:
                    state.completed = offset
        except RequestCancellationError as error:
            return RequestResult(
                spec=spec,
                outcome=RequestOutcome.CANCELLED,
                scheduled_offset_ns=spec.scheduled_offset_ns,
                started_offset_ns=started,
                first_output_offset_ns=state.first_output,
                completed_offset_ns=self._offset(spec.monotonic_origin_ns),
                token_offsets_ns=tuple(state.token_offsets),
                prompt_tokens=state.prompt_tokens,
                completion_tokens=state.completion_tokens,
                cached_tokens=state.cached_tokens,
                http_status=http_status,
                error_code="response-stream-policy",
                error_message=error.propagation.diagnostic or "request cancelled",
            )
        except Exception as error:
            return self._exception_result(spec, started, http_status, error)

        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=spec.scheduled_offset_ns,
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
