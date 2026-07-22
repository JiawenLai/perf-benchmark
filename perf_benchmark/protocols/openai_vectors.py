from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import ijson

from perf_benchmark.core.models import EmbeddingInput, RerankInput
from perf_benchmark.core.runtime import (
    RequestSpec,
    ResponseCompleted,
    ResponseFirstOutput,
    UsageReceived,
)
from perf_benchmark.protocols.http import HttpRequest, ProtocolDecodeError, json_request
from perf_benchmark.protocols.openai_chat import OpenAIChatClient, OpenAIChatTarget


@dataclass(frozen=True, slots=True)
class OpenAIEmbeddingTarget(OpenAIChatTarget):
    endpoint: str = "/v1/embeddings"
    stream: bool = False


@dataclass(frozen=True, slots=True)
class OpenAIRerankTarget(OpenAIChatTarget):
    endpoint: str = "/v1/rerank"
    stream: bool = False


class OpenAIEmbeddingEncoder:
    def encode(self, spec: RequestSpec, target: OpenAIEmbeddingTarget) -> HttpRequest:
        if not isinstance(spec.input, EmbeddingInput):
            raise TypeError("OpenAI embeddings require EmbeddingInput")
        return json_request(
            target,
            {
                "model": target.model,
                "input": list(spec.input.texts),
                "truncate_prompt_tokens": -1,
            },
            {"model", "input", "truncate_prompt_tokens"},
        )


class OpenAIRerankEncoder:
    def encode(self, spec: RequestSpec, target: OpenAIRerankTarget) -> HttpRequest:
        if not isinstance(spec.input, RerankInput):
            raise TypeError("OpenAI rerank requires RerankInput")
        return json_request(
            target,
            {
                "model": target.model,
                "query": spec.input.query,
                "documents": list(spec.input.documents),
                "truncate_prompt_tokens": -1,
            },
            {"model", "query", "documents", "truncate_prompt_tokens"},
        )


class UsageOnlyJsonDecoder:
    retained_bytes = 0

    def __init__(self, **_ignored) -> None:
        self._items = ijson.sendable_list()
        self._parser = ijson.items_coro(self._items, "usage")
        self._usage: Mapping[str, Any] | None = None
        self._finished = False

    def feed(self, data: bytes) -> None:
        if self._finished:
            raise ProtocolDecodeError("response already completed")
        try:
            self._parser.send(data)
        except (ijson.JSONError, ValueError) as error:
            raise ProtocolDecodeError(f"invalid JSON response: {error}") from error
        if self._items:
            item = self._items[-1]
            if isinstance(item, Mapping):
                self._usage = item
            self._items.clear()

    def finish(self) -> int | None:
        if self._finished:
            raise ProtocolDecodeError("response already completed")
        try:
            self._parser.close()
        except (ijson.JSONError, ValueError) as error:
            raise ProtocolDecodeError(f"invalid JSON response: {error}") from error
        self._finished = True
        usage = self._usage or {}
        return int(usage["prompt_tokens"]) if usage.get("prompt_tokens") is not None else None


class _VectorDecoder(UsageOnlyJsonDecoder):
    def feed(self, chunk):
        super().feed(chunk.data)
        return []

    def finish(self, offset_ns: int):
        prompt_tokens = super().finish()
        return [
            ResponseFirstOutput(offset_ns),
            UsageReceived(prompt_tokens or 0, 0, 0, offset_ns),
            ResponseCompleted(offset_ns),
        ]


class _UsageOnlyClient(OpenAIChatClient):
    decoder_type = _VectorDecoder


class OpenAIEmbeddingClient(_UsageOnlyClient):
    encoder_type = OpenAIEmbeddingEncoder


class OpenAIRerankClient(_UsageOnlyClient):
    encoder_type = OpenAIRerankEncoder
