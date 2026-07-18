from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import ijson

from perf_benchmark.core.models import EmbeddingInput, RerankInput
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.protocols.http import HttpRequest, ProtocolDecodeError
from perf_benchmark.protocols.client import TimedHttpClient
from perf_benchmark.protocols.openai_chat import OpenAIChatTarget


@dataclass(frozen=True, slots=True)
class OpenAIEmbeddingTarget(OpenAIChatTarget):
    endpoint: str = "/v1/embeddings"
    stream: bool = False


@dataclass(frozen=True, slots=True)
class OpenAIRerankTarget(OpenAIChatTarget):
    endpoint: str = "/v1/rerank"
    stream: bool = False


class OpenAIEmbeddingEncoder:
    def encode(
        self, spec: RequestSpec, target: OpenAIEmbeddingTarget
    ) -> HttpRequest:
        if not isinstance(spec.input, EmbeddingInput):
            raise TypeError("OpenAI embeddings require EmbeddingInput")
        return _json_request(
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
        return _json_request(
            target,
            {
                "model": target.model,
                "query": spec.input.query,
                "documents": list(spec.input.documents),
                "truncate_prompt_tokens": -1,
            },
            {"model", "query", "documents", "truncate_prompt_tokens"},
        )


@dataclass(frozen=True, slots=True)
class UsageSummary:
    prompt_tokens: int | None


class UsageOnlyJsonDecoder:
    def __init__(self) -> None:
        self._items = ijson.sendable_list()
        self._parser = ijson.items_coro(self._items, "usage")
        self._usage: Mapping[str, Any] | None = None
        self._finished = False

    @property
    def retained_bytes(self) -> int:
        return 0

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

    def finish(self) -> UsageSummary:
        if self._finished:
            raise ProtocolDecodeError("response already completed")
        try:
            self._parser.close()
        except (ijson.JSONError, ValueError) as error:
            raise ProtocolDecodeError(f"invalid JSON response: {error}") from error
        self._finished = True
        prompt_tokens = None
        if self._usage is not None and self._usage.get("prompt_tokens") is not None:
            prompt_tokens = int(self._usage["prompt_tokens"])
        return UsageSummary(prompt_tokens)


class _UsageOnlyClient(TimedHttpClient):
    def __init__(
        self,
        target,
        encoder,
        *,
        timeout_s: float,
        max_connections: int,
        monotonic_ns,
    ) -> None:
        self.target = target
        self.encoder = encoder
        super().__init__(
            timeout_s=timeout_s,
            max_connections=max_connections,
            monotonic_ns=monotonic_ns,
        )

    async def execute(self, spec: RequestSpec, observer) -> RequestResult:
        started = self._offset()
        request = self.encoder.encode(spec, self.target)
        decoder = UsageOnlyJsonDecoder()
        http_status = None
        try:
            async with self.transport.send(request) as response:
                http_status = response.status
                if response.status != 200:
                    body = (await response.read()).decode("utf-8", errors="replace")
                    return self._error_result(
                        spec,
                        RequestOutcome.HTTP_ERROR,
                        started,
                        response.status,
                        f"http_{response.status}",
                        f"{response.reason} {body}".strip(),
                    )
                async for data in response.iter_bytes():
                    decoder.feed(data)
                usage = decoder.finish()
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError as error:
            return self._error_result(
                spec,
                RequestOutcome.TIMEOUT,
                started,
                http_status,
                "timeout",
                str(error) or "request timed out",
            )
        except ProtocolDecodeError as error:
            return self._error_result(
                spec,
                RequestOutcome.PROTOCOL_ERROR,
                started,
                http_status,
                "protocol_error",
                str(error),
            )
        except Exception as error:
            return self._error_result(
                spec,
                RequestOutcome.CLIENT_ERROR,
                started,
                http_status,
                type(error).__name__,
                str(error),
            )

        completed = self._offset()
        observer.on_first_output(completed)
        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=started,
            started_offset_ns=started,
            first_output_offset_ns=completed,
            completed_offset_ns=completed,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=0,
            http_status=http_status,
        )

class OpenAIEmbeddingClient(_UsageOnlyClient):
    def __init__(
        self,
        target: OpenAIEmbeddingTarget,
        *,
        timeout_s: float = 6 * 60 * 60,
        max_connections: int = 0,
        monotonic_ns=time.monotonic_ns,
    ) -> None:
        super().__init__(
            target,
            OpenAIEmbeddingEncoder(),
            timeout_s=timeout_s,
            max_connections=max_connections,
            monotonic_ns=monotonic_ns,
        )


class OpenAIRerankClient(_UsageOnlyClient):
    def __init__(
        self,
        target: OpenAIRerankTarget,
        *,
        timeout_s: float = 6 * 60 * 60,
        max_connections: int = 0,
        monotonic_ns=time.monotonic_ns,
    ) -> None:
        super().__init__(
            target,
            OpenAIRerankEncoder(),
            timeout_s=timeout_s,
            max_connections=max_connections,
            monotonic_ns=monotonic_ns,
        )


def _json_request(target, body: dict[str, Any], reserved: set[str]) -> HttpRequest:
    if any(key.lower() == "authorization" for key in target.extra_headers):
        raise ValueError("extra headers must not override Authorization")
    conflicting = reserved.intersection(target.extra_body)
    if conflicting:
        raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")
    body.update(target.extra_body)
    headers = {
        "Authorization": f"Bearer {target.api_key}",
        "Content-Type": "application/json",
        **target.extra_headers,
    }
    url = f"{target.base_url.rstrip('/')}/{target.endpoint.lstrip('/')}"
    return HttpRequest(url, headers, body)
