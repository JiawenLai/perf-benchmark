from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from perf_benchmark.core.models import CompletionInput
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import HttpRequest, ProtocolDecodeError, json_request
from perf_benchmark.protocols.openai_chat import (
    FirstOutputReceived,
    OpenAIChatClient,
    OpenAIChatDecoder,
    OpenAIChatTarget,
    ResponseCompleted,
    TextDelta,
    _usage_events,
)


@dataclass(frozen=True, slots=True)
class OpenAICompletionTarget(OpenAIChatTarget):
    endpoint: str = "/v1/completions"


class OpenAICompletionEncoder:
    _RESERVED = {"model", "prompt", "stream", "stream_options", "max_tokens"}

    def encode(self, spec: RequestSpec, target: OpenAICompletionTarget) -> HttpRequest:
        if not isinstance(spec.input, CompletionInput):
            raise TypeError("OpenAI completions require CompletionInput")
        body: dict[str, Any] = {
            "model": target.model,
            "prompt": spec.input.prompt,
            "stream": target.stream,
        }
        if target.stream:
            body["stream_options"] = {"include_usage": True}
        if spec.max_output_tokens is not None:
            body["max_tokens"] = spec.max_output_tokens
        return json_request(target, body, self._RESERVED)


class OpenAICompletionDecoder(OpenAIChatDecoder):
    def _decode_object(self, data: Mapping[str, Any], offset_ns: int):
        events = _usage_events(data, offset_ns)
        choices = data.get("choices") or []
        if not choices:
            return events
        text = choices[0].get("text")
        if text is not None and not self._seen_output:
            self._seen_output = True
            events.insert(0, FirstOutputReceived(offset_ns))
        if text is not None:
            events.append(TextDelta(str(text), offset_ns))
        return events

    def _decode_non_stream(self, data: Mapping[str, Any], offset_ns: int):
        choices = data.get("choices") or []
        if not choices:
            raise ProtocolDecodeError("non-stream completion response has no choices")
        text = choices[0].get("text")
        events = [FirstOutputReceived(offset_ns), TextDelta(str(text or ""), offset_ns)]
        events.extend(_usage_events(data, offset_ns, required=True))
        events.append(ResponseCompleted(offset_ns))
        return events


class OpenAICompletionClient(OpenAIChatClient):
    encoder_type = OpenAICompletionEncoder
    decoder_type = OpenAICompletionDecoder
