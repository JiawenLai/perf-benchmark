"""Request construction, bounded preparation and body ownership for Rust executors."""

from __future__ import annotations

from abc import abstractmethod
import asyncio
import base64
import hashlib
import hmac
import json
import random
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from itertools import accumulate
from typing import TYPE_CHECKING

import orjson

if TYPE_CHECKING:
    from perf_benchmark._native import PreparedBody as NativeBody

from perf_benchmark.pipeline.contracts.executor import (AttemptInput, ExecutorPlugin, ExecutorTrial,
    TurnRequestFacts,)
from perf_benchmark.pipeline.resources import finish_task
from perf_benchmark.pipeline.hooks import require_request_parameters
from perf_benchmark.core import validation
from perf_benchmark.core.launch_environment import credential
from perf_benchmark.core.models import thaw_snapshot


def validate_api_keys(settings: dict) -> None:
    sampling = settings.setdefault("api_key_sampling", "uniform")
    if sampling not in ("uniform", "weighted"):
        raise ValueError("api_key_sampling must be uniform or weighted")
    entries = settings.setdefault("api_keys", [])
    if not isinstance(entries, list):
        raise ValueError("api_keys must be a list")
    normalized, names = [], set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or set(entry) - {"env", "weight"}:
            raise ValueError(f"api_keys[{index}] must contain only env and optional weight")
        name = entry.get("env")
        if not isinstance(name, str) or not name.strip() or "\x00" in name or "=" in name:
            raise ValueError(f"api_keys[{index}].env must be a nonempty environment variable name")
        if name in names:
            raise ValueError("api_keys contains duplicate environment variable names")
        names.add(name)
        item = {"env": name}
        if sampling == "uniform":
            if "weight" in entry:
                raise ValueError("api_keys weights require api_key_sampling=weighted")
        else:
            item["weight"] = validation.positive_number(
                entry.get("weight", 1), f"api_keys[{index}].weight", allow_zero=True)
        normalized.append(item)
    if sampling == "weighted":
        validation.positive_number(sum(item["weight"] for item in normalized), "api_keys weights total")
    if normalized and any(name.lower() == "authorization" for name in settings.get("extra_headers", {})):
        raise ValueError("extra_headers conflicts with managed Authorization header")
    settings["api_keys"] = normalized


def merge_request_parameters(base: dict, extra: Mapping[str, object]) -> dict:
    if conflict := base.keys() & extra.keys():
        raise ValueError(f"request parameters conflict with generated fields: {', '.join(sorted(conflict))}")
    return {**base, **extra}


def require_disjoint_request_fields(parameters, fields):
    if conflict := parameters.keys() & fields:
        raise ValueError(f"request parameters conflict with dataset fields: {', '.join(sorted(conflict))}")


def needs_snapshot_collision_check(settings, value):
    return bool(settings.get("request_parameters")) and settings.get("_validated_snapshots") is not value.payloads


def encode_request_parameters(parameters, encoded=None):
    if not encoded:
        return orjson.dumps(parameters)
    members = []
    for name, value in parameters.items():
        cached = encoded.get(name)
        if cached is not None and (
            cached[0] is value or (type(cached[0]) is type(value) and cached[0] == value)
        ):
            members.append(cached[1])
        else:
            members.append(orjson.dumps({name: value})[1:-1])
    return b"{" + b",".join(members) + b"}"


def tool_content_record(metadata: object) -> dict[str, object] | None:
    if not isinstance(metadata, Mapping) or metadata.get("tool_content") != "text":
        return None
    return {"tool_content": "text", "converted_tool_calls": _tool_count(metadata.get("converted_tool_calls", 0)),
            "converted_tool_results": _tool_count(metadata.get("converted_tool_results", 0))}


def validate_cache_isolation(settings: dict, *, prefix: bool = True) -> None:
    mode = settings.setdefault("cache_isolation", "none")
    if mode not in ("none", "salt", "first_turn_prefix"):
        raise ValueError("cache_isolation must be none, salt or first_turn_prefix")
    if mode == "first_turn_prefix" and not prefix:
        raise ValueError("first_turn_prefix requires a text completion, chat or Responses executor")


def cache_phase(value: AttemptInput) -> str:
    return "warmup" if value.cache_domain == "service_warmup" else "formal"


def json_prefix_segments(payload: memoryview, offset: int | None, marker: str):
    """Splice a JSON-escaped prefix at a protocol-validated string offset."""
    if offset is None:
        raise ValueError("first_turn_prefix requires a first user text or prompt")
    return payload[:offset], orjson.dumps(marker)[1:-1], payload[offset:]


def execution_fingerprint(url, parameters, *, cache_isolation, tool_content=None) -> str:
    payload = [url, {key: item for key, item in parameters.items() if key not in {"cache_salt", "max_tokens"}},
               {"cache_isolation": cache_isolation}]
    if tool_content is not None:
        payload.append(dict(tool_content))
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _tool_count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("converted tool counts must be non-negative integers")
    return value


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
    validate_request_parameters: Callable[[dict], None] | None = None
    snapshot_kind: str | None = None
    snapshot_defaults: tuple[tuple[str, object], ...] = ()
    snapshot_stream_usage = False

    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings
        self._cache_isolation_key = secrets.token_bytes(32)
        keys = []
        for entry in settings.get("api_keys", ()):
            key = credential(entry["env"])
            if key is None or not key.strip() or "\r" in key or "\n" in key:
                raise ValueError("configured API key environment variable must contain a nonempty single-line value")
            keys.append(key)
        self._api_keys = tuple(keys)
        self._api_key_cumulative_weights = (
            tuple(accumulate(entry["weight"] for entry in settings["api_keys"]))
            if settings.get("api_key_sampling") == "weighted" else None)

    def request_headers(self, settings: Mapping[str, object], value: AttemptInput | None = None,
    ) -> dict[str, str]:
        headers = {"Content-Type": "application/json", **settings.get("extra_headers", {})}
        if value is not None and value.turn.extra_headers_payload_ref is not None:
            with value.payloads.view(value.turn.extra_headers_payload_ref) as payload:
                extra = orjson.loads(payload)
            validation.validate_extra_headers(extra)
            if {name.lower() for name in extra} & {name.lower() for name in headers}:
                raise ValueError("dataset headers conflict with executor extra_headers")
            headers.update(extra)
        if self._api_keys:
            if any(name.lower() == "authorization" for name in headers):
                raise ValueError("extra_headers conflicts with managed Authorization header")
            key = (random.choice(self._api_keys) if self._api_key_cumulative_weights is None
                else random.choices(self._api_keys, cum_weights=self._api_key_cumulative_weights, k=1)[0]
            )
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def cache_salt(self, value: AttemptInput, settings: Mapping[str, object]) -> str | None:
        if settings.get("cache_isolation", "none") != "salt":
            return None
        return base64.urlsafe_b64encode(self._cache_identity(value, settings)).rstrip(b"=").decode("ascii")

    def cache_marker(self, value: AttemptInput, settings: Mapping[str, object]) -> str | None:
        if settings.get("cache_isolation", "none") != "first_turn_prefix":
            return None
        return f"[rid:{self._cache_identity(value, settings).hex()[:12]}]\n\n"

    def _cache_identity(self, value: AttemptInput, settings: Mapping[str, object]) -> bytes:
        phase = cache_phase(value)
        cycle = value.session.metadata.get("cycle", 0) if phase == "formal" else 0
        scope = value.session.metadata.get("replay_graph_id", cycle)
        identity = f"{settings['_trial_id']}:{phase}:{scope}".encode()
        return hmac.digest(self._cache_isolation_key, identity, "sha256")

    def validate_observation(self):
        headers = self.settings.get("extra_headers", {})
        if not isinstance(headers, Mapping):
            raise TypeError("Executor headers must be a mapping")
        if any(key.lower() in {"traceparent", "tracestate"} for key in headers):
            raise ValueError("managed tracing conflicts with Executor trace headers")

    def snapshot_generated_fields(self, settings, fixed):
        names = {"model", *(key for key, _ in self.snapshot_defaults)}
        if "stream" in settings:
            names.add("stream")
        if self.snapshot_stream_usage and settings.get("stream"):
            names.add("stream_options")
        if settings.get("cache_isolation") == "salt":
            names.add("cache_salt")
        return names

    def settings_for_trial(self, trial: ExecutorTrial, ctx=None) -> dict:
        settings = thaw_snapshot(self.settings)
        parameters = require_request_parameters(thaw_snapshot(trial.request_parameters))
        if self.validate_request_parameters is not None:
            self.validate_request_parameters(parameters)
        settings["request_parameters"] = parameters
        settings["_trial_id"] = trial.id
        if not parameters:
            return settings
        common = dict(self.snapshot_defaults)
        common.update({key: settings[key] for key in ("model", "stream", "max_tokens") if key in settings})
        if self.snapshot_stream_usage and settings.get("stream"):
            common["stream_options"] = {"include_usage": True}
        common.update(parameters)
        settings["_encoded_request_parameters"] = {
            key: (value, json.dumps({key: value}, ensure_ascii=False, separators=(",", ":")).encode()[1:-1])
            for key, value in common.items()
        }
        if self.snapshot_kind is not None and ctx is not None and ctx.snapshots is not None:
            for (kind, fixed, mid_system), fields in ctx.snapshots.fields.items():
                if kind == self.snapshot_kind:
                    if fields is None:
                        raise ValueError(f"{kind} request parameters require object snapshots")
                    names = dict.fromkeys(self.snapshot_generated_fields(settings, fixed) | parameters.keys())
                    self.validate_snapshot_fields(settings, names, fields, mid_system)
            settings["_validated_snapshots"] = ctx.snapshots.payloads
        return settings

    def validate_snapshot_fields(self, settings, names, fields, mid_system):
        require_disjoint_request_fields(names, fields)

    @abstractmethod
    def build_request(self, value: AttemptInput, settings: Mapping[str, object]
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
        request_facts = spec.request_facts or TurnRequestFacts(value.turn.requested_output_tokens)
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
