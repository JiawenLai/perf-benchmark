from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import hashlib
import json
import os

from perf_benchmark.pipeline.payloads import BlobStore, PayloadRef
from perf_benchmark.pipeline.contracts.executor import TurnRequestFacts
from perf_benchmark.plugins.executor.openai_chat.content import attempt_message_segments
from perf_benchmark.plugins.executor.openai_chat.profiles import request_profile
from perf_benchmark.runtime.http import PreparedBody
from perf_benchmark.runtime.http_executor import HttpRequestSpec

_MAX_INLINE_PARAMETERS_BYTES = 64 * 1024


def build_chat_request(value, settings, cache_salt=None):
    turn = value.turn
    if turn.input_kind != "chat":
        raise TypeError(f"openai-chat requires chat input, got {turn.input_kind}")
    if not settings.get("base_url") or not settings.get("model"):
        raise ValueError("base_url and model are required")
    defaults = deepcopy(settings.get("request_defaults", {}))
    if "messages" in defaults or "max_completion_tokens" in defaults:
        raise ValueError("request_defaults must use max_tokens and must not contain messages")
    max_tokens = turn.requested_output_tokens
    if max_tokens is None:
        max_tokens = defaults.get("max_tokens")
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
        raise ValueError(
            f"{turn.id}: requested_output_tokens or request_defaults.max_tokens required"
        )
    stream = bool(settings.get("stream", True))
    parameters = {
        **defaults,
        "model": settings["model"],
        "max_tokens": max_tokens,
        "stream": stream,
    }
    if cache_salt is not None:
        parameters["cache_salt"] = cache_salt
    fixed = turn.metadata.get("dataset_output_policy") == "fixed"
    natural = turn.metadata.get("dataset_output_policy") == "natural"
    if natural and parameters.get("ignore_eos") is True:
        raise ValueError("natural output conflicts with ignore_eos")
    if fixed:
        if (
            any(parameters.get(key) for key in ("stop", "stop_token_ids"))
            or parameters.get("ignore_eos") is False
        ):
            raise ValueError("fixed output conflicts with explicit stop conditions")
        parameters["ignore_eos"] = True
    headers = dict(settings.get("headers", {}))
    key = os.getenv(str(settings.get("api_key_env", "PERF_TARGET_API_KEY")))
    if key:
        headers.setdefault("Authorization", f"Bearer {key}")

    def body(spec):
        parameters = spec.parameters
        effective = parameters.get("max_tokens")
        if "max_completion_tokens" in parameters:
            raise ValueError("request parameters must use max_tokens for the output target")
        if isinstance(effective, bool) or not isinstance(effective, int) or effective <= 0:
            raise ValueError("request max_tokens must be a positive integer")
        if fixed and (
            effective != max_tokens
            or parameters.get("ignore_eos") is not True
            or any(parameters.get(key) for key in ("stop", "stop_token_ids"))
        ):
            raise ValueError("request parameters violate the fixed output contract")
        if natural and parameters.get("ignore_eos") is True:
            raise ValueError("request parameters violate the natural output contract")
        effective_stream = parameters.get("stream")
        if not isinstance(effective_stream, bool):
            raise TypeError("request stream must be a boolean")
        spec.mode, spec.streaming = ("sse" if effective_stream else "json"), effective_stream
        if effective_stream:
            stream_options = parameters.get("stream_options", {})
            if not isinstance(stream_options, dict):
                raise TypeError("request stream_options must be an object")
            parameters["stream_options"] = {"include_usage": True, **stream_options}
        else:
            parameters.pop("stream_options", None)
        metadata = {}
        if cache_salt is not None:
            metadata["cache_salt_applied"] = True
        metadata["execution_fingerprint"] = hashlib.sha256(
            json.dumps(
                [
                    spec.url,
                    {
                        key: value
                        for key, value in parameters.items()
                        if key not in {"cache_salt", "max_tokens"}
                    },
                    {"cache_salt_on_cycle": settings.get("cache_salt_on_cycle", True)},
                ],
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        body = _build_body(parameters, value)
        try:
            profile = request_profile(value, parameters, body.content_length,
                                      "cycle_salt_applied" if cache_salt else
                                      "cycle_salt_first_cycle" if settings.get("cache_salt_on_cycle", True)
                                      else "disabled")
            spec.request_facts = TurnRequestFacts(effective, metadata, profile)
            return body
        except BaseException:
            body.release()
            raise

    return HttpRequestSpec(
        str(settings["base_url"]).rstrip("/")
        + str(settings.get("endpoint", "/v1/chat/completions")),
        parameters,
        body,
        headers,
        mode="sse" if stream else "json",
        streaming=stream,
    )


def _snapshot_body(
    parameters: Mapping[str, object],
    snapshot: PayloadRef,
    payloads: BlobStore,
) -> PreparedBody:
    encoded = json.dumps(dict(parameters), ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    if len(encoded) > _MAX_INLINE_PARAMETERS_BYTES:
        raise ValueError("inline request parameters exceed 64 KiB")
    prefix = b"{" if encoded == b"{}" else encoded[:-1] + b","
    value = payloads.view(snapshot)
    try:
        if len(value) < 2 or value[0] != ord("{") or value[-1] != ord("}"):
            raise ValueError("snapshot payload must be a JSON object")
        inner = value[1:-1]
        return PreparedBody(
            (prefix, inner, b"}"),
            len(prefix) + len(inner) + 1,
        )
    finally:
        value.release()


def _build_body(parameters, value) -> PreparedBody:
    turn = value.turn
    if turn.context_mode == "snapshot":
        return _snapshot_body(parameters, turn.request_payload_ref, value.payloads)
    messages = attempt_message_segments(value)
    try:
        return _request_body(parameters, messages)
    except BaseException:
        for value in messages:
            if isinstance(value, memoryview):
                value.release()
        raise


def _request_body(
    parameters: Mapping[str, object],
    messages: tuple[bytes | memoryview, ...],
) -> PreparedBody:
    encoded = json.dumps(
        dict(parameters),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > _MAX_INLINE_PARAMETERS_BYTES:
        raise ValueError("inline request parameters exceed 64 KiB")
    prefix = b'{"messages":[' if encoded == b"{}" else encoded[:-1] + b',"messages":['
    suffix = b"]}"
    segments: list[bytes | memoryview] = [prefix]
    for index, value in enumerate(messages):
        if index:
            segments.append(b",")
        segments.append(value)
    segments.append(suffix)
    return PreparedBody(
        tuple(segments),
        sum(len(segment) for segment in segments),
    )
