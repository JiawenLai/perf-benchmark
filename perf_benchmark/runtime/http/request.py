"""Request construction, bounded preparation and body ownership for Rust executors."""

from __future__ import annotations

from abc import abstractmethod
import asyncio
import base64
import hmac
import json
import os
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from perf_benchmark._native import PreparedBody as NativeBody

from perf_benchmark.pipeline.contracts.executor import (
    AttemptInput,
    ExecutorPlugin,
    ExecutorTrial,
    TurnRequestFacts,
)
from perf_benchmark.pipeline.resources import finish_task


def validate_extra_headers(value: object) -> dict[str, str]:
    if not isinstance(value, dict) or any(
        not isinstance(key, str) or not isinstance(item, str)
        for key, item in value.items()
    ):
        raise ValueError("extra_headers must contain string keys and values")
    names = [key.lower() for key in value]
    if len(names) != len(set(names)):
        raise ValueError("extra_headers contains duplicate header names")
    reserved = set(names) & {"host", "content-type", "content-length"}
    if reserved:
        raise ValueError(f"extra_headers conflicts with managed headers: {', '.join(sorted(reserved))}")
    return value


def request_headers(settings: Mapping[str, object]) -> dict[str, str]:
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if key := os.getenv(str(settings.get("api_key_env", "PERF_TARGET_API_KEY"))):
        headers["Authorization"] = f"Bearer {key}"
    extra = settings.get("extra_headers", {})
    if any(name.lower() in {key.lower() for key in headers} for name in extra):
        raise ValueError("extra_headers conflicts with generated Authorization header")
    return {**headers, **extra}


def validate_extra_body(value: object, *, owned: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError("extra_body must be a JSON object with string keys")
    if conflict := set(value) & owned:
        raise ValueError(f"extra_body conflicts with generated fields: {', '.join(sorted(conflict))}")
    try:
        encoded = json.dumps(value, allow_nan=False, ensure_ascii=False).encode()
    except (TypeError, ValueError) as exc:
        raise ValueError("extra_body must contain finite JSON values") from exc
    if len(encoded) > 64 * 1024:
        raise ValueError("extra_body must not exceed 64 KiB")
    return value


def merge_extra_body(base: dict, extra: Mapping[str, object]) -> dict:
    if conflict := base.keys() & extra.keys():
        raise ValueError(f"extra_body conflicts with generated fields: {', '.join(sorted(conflict))}")
    return {**base, **extra}


@dataclass(frozen=True, slots=True)
class PreparedBody:
    segments: tuple[bytes | memoryview, ...]
    content_length: int
    content_type: str = "application/json"

    def release(self) -> None:
        for segment in self.segments:
            if isinstance(segment, memoryview):
                segment.release()


@dataclass(slots=True)
class HttpRequestSpec:
    url: str
    parameters: dict
    build_body: Callable[[HttpRequestSpec], Awaitable[PreparedBody]]
    headers: dict[str, str] = field(default_factory=dict)
    method: str = "POST"
    retain_output: bool = False
    streaming: bool = False
    request_facts: TurnRequestFacts | None = None
    response_expectations: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class PreparedRequest:
    input: AttemptInput
    spec: HttpRequestSpec
    body: PreparedBody
    request_facts: TurnRequestFacts

    native_body: NativeBody | None = None
    native_attempt: object | None = None
    release_task: asyncio.Task | None = None
    release_done: bool = False

    async def close(self):
        if self.native_body is not None:
            self.native_body.release()
        self.body.release()
        self.native_attempt = None


class HttpRequestPlugin(ExecutorPlugin):
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings
        self._cache_salt_key = secrets.token_bytes(32)

    def cache_salt(self, value: AttemptInput, settings: Mapping[str, object]) -> str | None:
        if not settings.get("cache_salt_enabled", False):
            return None
        phase = "warmup" if value.session.metadata.get("warmup") is True else "formal"
        cycle = value.session.metadata.get("cycle", 0) if phase == "formal" else 0
        identity = f"{settings['_trial_id']}:{phase}:{cycle}".encode()
        digest = hmac.digest(self._cache_salt_key, identity, "sha256")
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    def validate_observation(self):
        headers = self.settings.get("extra_headers", {})
        if not isinstance(headers, Mapping):
            raise TypeError("Executor headers must be a mapping")
        if any(key.lower() in {"traceparent", "tracestate"} for key in headers):
            raise ValueError("managed tracing conflicts with Executor trace headers")

    @abstractmethod
    def settings_for_trial(self, trial: ExecutorTrial) -> Mapping[str, object]: ...

    @abstractmethod
    def build_request(
        self, value: AttemptInput, settings: Mapping[str, object]
    ) -> HttpRequestSpec: ...


class RequestRuntime:
    def __init__(self, plugin, settings, cancellation):
        self.plugin, self.settings = plugin, dict(settings)
        self.cancellation = cancellation
        self._preparations = set()
        self._preparation_error = None
        self._prepared = {}
        self._close_task = None

    async def prepare_attempt(self, value: AttemptInput):
        if self._close_task is not None:
            raise RuntimeError("HTTP runtime is closed")
        spec = self.plugin.build_request(value, self.settings)
        self.propagate_trace(value, spec)
        spec.retain_output = value.turn.context_mode == "live" and not value.is_final_turn
        task = asyncio.create_task(self._prepare(value, spec))
        self._preparations.add(task)
        task.add_done_callback(self._prepared_done)
        try:
            return await asyncio.shield(task)
        except Exception as exc:
            if self._preparation_error is exc:
                self._preparation_error = None
            raise

    def propagate_trace(self, value, spec):
        if value.trace_context is not None:
            if any(key.lower() in {"traceparent", "tracestate"} for key in spec.headers):
                raise ValueError("managed tracing conflicts with Executor trace headers")
            spec.headers = {**spec.headers, "traceparent": value.trace_context.traceparent}

    def _prepared_done(self, task):
        self._preparations.discard(task)
        if not task.cancelled():
            error = task.exception()
            self._preparation_error = self._preparation_error or error

    async def _prepare(self, value, spec):
        body = await spec.build_body(spec)
        if not isinstance(body, PreparedBody):
            raise TypeError("Rust execution requires a segmented PreparedBody")
        request_facts = spec.request_facts or TurnRequestFacts(
            value.turn.requested_output_tokens
        )
        prepared = PreparedRequest(value, spec, body, request_facts)
        self._prepared[id(prepared)] = prepared
        return prepared

    async def release(self, prepared):
        if self._prepared.pop(id(prepared), None) is not None:
            await prepared.close()

    async def close(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await finish_task(self._close_task)

    async def _close(self):
        await asyncio.gather(*tuple(self._preparations), return_exceptions=True)
        for prepared in tuple(self._prepared.values()):
            await self.release(prepared)
        if self._preparation_error is not None:
            raise self._preparation_error
