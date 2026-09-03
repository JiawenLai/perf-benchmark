from __future__ import annotations

import json
from typing import Any

import orjson

from perf_benchmark.core.errors import ProtocolError

from perf_benchmark.runtime.response import DecodedContent, IncompleteResponse, OutputProgress


class ChatDecoder:
    def __init__(self, mode: str, retain_output: bool):
        self.mode = mode
        self.usage = {}
        self.content_parts = [] if retain_output else None
        self.reasoning_parts = [] if retain_output else None
        self.tool_calls = {} if retain_output else None
        self.function_call = {"name": "", "arguments": ""} if retain_output else None
        self.output_chars = 0
        self.done = False
        self.finish_reason = None

    def feed(self, frame):
        if self.mode == "json":
            self._read_json(frame.data)
            self.done = True
            return None
        if frame.data == "[DONE]":
            self.done = True
            return OutputProgress(terminal=True)
        chars = self._apply_value(_json_object(frame.data, "stream event"))
        return OutputProgress(chars) if chars else None

    def finish(self, termination):
        error = None
        if termination == "succeeded":
            if not self.done:
                error = IncompleteResponse("OpenAI stream ended before [DONE]")
            if self.mode == "sse" and not self.output_chars:
                error = error or ProtocolError("OpenAI stream completed without output chunks")
        if error is not None:
            termination = "failed"
        partial_tool = (
            termination != "succeeded"
            and (
                bool(self.tool_calls)
                or bool(self.function_call and any(self.function_call.values()))
            )
            and self.finish_reason not in {"tool_calls", "function_call"}
        )
        return DecodedContent(
            self._continuation() if termination != "failed" and not partial_tool else None,
            self.output_chars,
            dict(self.usage),
            self.finish_reason,
            not partial_tool,
            error=error,
        )

    def _continuation(self) -> bytes | None:
        if self.content_parts is None:
            return None
        message: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(self.content_parts),
        }
        reasoning = "".join(self.reasoning_parts or ())
        if reasoning:
            message["reasoning_content"] = reasoning
        if self.tool_calls:
            message["tool_calls"] = [self.tool_calls[index] for index in sorted(self.tool_calls)]
        if self.function_call and any(self.function_call.values()):
            message["function_call"] = self.function_call
        return json.dumps(
            message,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")

    def _read_json(self, data) -> None:
        value = _json_object(data, "JSON response")
        choices = value.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProtocolError("OpenAI JSON response has no choices")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise ProtocolError("OpenAI JSON response choice must be an object")
        message = choice.get("message")
        reason = choice.get("finish_reason")
        self.finish_reason = (
            reason
            if isinstance(reason, str)
            and reason in {"stop", "length", "tool_calls", "function_call", "content_filter"}
            else None
        )
        if not isinstance(message, dict):
            raise ProtocolError("OpenAI JSON response has no message")
        content = message.get("content")
        if not isinstance(content, str):
            content = ""
        reasoning = message.get("reasoning_content", message.get("reasoning", ""))
        if not isinstance(reasoning, str):
            reasoning = ""
        self.output_chars = len(content) + len(reasoning)
        if self.content_parts is not None:
            self.content_parts.append(content)
            if reasoning:
                assert self.reasoning_parts is not None
                self.reasoning_parts.append(reasoning)
            self._retain_complete_tool_calls(message)
        self.output_chars += _tool_output_chars(message)
        self._record_usage(value.get("usage"))

    def _apply_value(self, event: dict[str, Any]) -> int:
        self._record_usage(event.get("usage"))
        chars = 0
        choices = event.get("choices")
        if not isinstance(choices, list):
            return 0
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            if isinstance(choice.get("finish_reason"), str):
                reason = choice["finish_reason"]
                self.finish_reason = (
                    reason
                    if reason in {"stop", "length", "tool_calls", "function_call", "content_filter"}
                    else None
                )
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                continue
            text = delta.get("content")
            thought = delta.get("reasoning_content")
            if not isinstance(thought, str) or not thought:
                thought = delta.get("reasoning")
            if isinstance(text, str) and text:
                if self.content_parts is not None:
                    self.content_parts.append(text)
                chars += len(text)
            if isinstance(thought, str) and thought:
                if self.reasoning_parts is not None:
                    self.reasoning_parts.append(thought)
                chars += len(thought)
            chars += self._tool_delta_chars(delta)
        if chars:
            self.output_chars += chars
        return chars

    def _tool_delta_chars(self, delta: dict[str, Any]) -> int:
        chars = 0
        tool_calls = delta.get("tool_calls")
        if isinstance(tool_calls, list):
            for raw in tool_calls:
                if not isinstance(raw, dict):
                    continue
                function = raw.get("function")
                if not isinstance(function, dict):
                    function = {}
                name = function.get("name")
                arguments = function.get("arguments")
                if isinstance(name, str):
                    chars += len(name)
                if isinstance(arguments, str):
                    chars += len(arguments)
                if self.tool_calls is not None:
                    _merge_tool_call(self.tool_calls, raw, name, arguments)
        function = delta.get("function_call")
        if isinstance(function, dict):
            for key in ("name", "arguments"):
                value = function.get(key)
                if isinstance(value, str):
                    chars += len(value)
                    if self.function_call is not None:
                        self.function_call[key] += value
        return chars

    def _retain_complete_tool_calls(self, message: dict[str, Any]) -> None:
        if self.tool_calls is not None:
            for index, raw in enumerate(message.get("tool_calls") or ()):
                if isinstance(raw, dict):
                    self.tool_calls[index] = raw
        function = message.get("function_call")
        if self.function_call is not None and isinstance(function, dict):
            for key in ("name", "arguments"):
                value = function.get(key)
                if isinstance(value, str):
                    self.function_call[key] = value

    def _record_usage(self, usage: object) -> None:
        if not isinstance(usage, dict):
            return
        for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(name)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                self.usage[name] = value
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
            self.usage["cached_tokens"] = details["cached_tokens"]


def _tool_output_chars(message: dict[str, Any]) -> int:
    chars = 0
    for raw in message.get("tool_calls") or ():
        if not isinstance(raw, dict):
            continue
        function = raw.get("function")
        if isinstance(function, dict):
            chars += sum(
                len(value)
                for key in ("name", "arguments")
                if isinstance((value := function.get(key)), str)
            )
    function = message.get("function_call")
    if isinstance(function, dict):
        chars += sum(
            len(value)
            for key in ("name", "arguments")
            if isinstance((value := function.get(key)), str)
        )
    return chars


def _merge_tool_call(
    target: dict[int, dict[str, Any]],
    raw: dict[str, Any],
    name: object,
    arguments: object,
) -> None:
    index = raw.get("index")
    if not isinstance(index, int):
        index = 0
    current = target.setdefault(
        index,
        {
            "id": "",
            "type": "function",
            "function": {"name": "", "arguments": ""},
        },
    )
    for key in ("id", "type"):
        value = raw.get(key)
        if isinstance(value, str) and value:
            current[key] = value
    function = current["function"]
    if isinstance(name, str):
        function["name"] += name
    if isinstance(arguments, str):
        function["arguments"] += arguments


def _json_object(data: str | bytearray, source: str) -> dict[str, Any]:
    try:
        value = orjson.loads(data)
    except orjson.JSONDecodeError as exc:
        raise ProtocolError(
            f"invalid OpenAI {source}: line {exc.lineno}, column {exc.colno}"
        ) from None
    if not isinstance(value, dict):
        raise ProtocolError(f"OpenAI {source} must be an object")
    if "error" in value:
        raise ProtocolError(f"OpenAI {source} reported an upstream error")
    return value


__all__ = ["ChatDecoder"]
