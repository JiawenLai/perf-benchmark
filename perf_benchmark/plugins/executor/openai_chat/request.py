from __future__ import annotations

import asyncio

from collections.abc import Mapping
from copy import deepcopy
import json
import orjson

from perf_benchmark.pipeline.preparation.payloads import BlobStore, PayloadRef
from perf_benchmark.pipeline.contracts.executor import TurnRequestFacts
from perf_benchmark.plugins.executor.openai_chat.content import attempt_message_segments
from perf_benchmark.plugins.executor.openai_chat.profiles import request_profile
from perf_benchmark.plugins.executor.openai_chat.system_prompt import (
    VERBATIM_SYSTEM_PROMPT_ERROR,
    apply_system_profile,
    merge_system_prompt,
)
from perf_benchmark.runtime.http.request import PreparedBody, HttpRequestSpec
from perf_benchmark.runtime.http.request import (
    execution_fingerprint, merge_extra_body, tool_content_record,
)

_MAX_INLINE_PARAMETERS_BYTES = 64 * 1024


def build_chat_request(value, settings, headers, cache_salt=None):
    turn = value.turn
    if turn.input_kind != "chat":
        raise TypeError(f"openai-chat requires chat input, got {turn.input_kind}")
    if not settings.get("base_url") or not settings.get("model"):
        raise ValueError("base_url and model are required")
    extra = deepcopy(settings.get("extra_body", {}))
    max_tokens = turn.requested_output_tokens
    if max_tokens is None:
        max_tokens = settings.get("max_tokens")
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
        raise ValueError(
            f"{turn.id}: requested_output_tokens or executor.max_tokens required"
        )
    stream = bool(settings.get("stream", True))
    parameters = {
        "model": settings["model"],
        "max_tokens": max_tokens,
        "stream": stream,
    }
    if cache_salt is not None:
        parameters["cache_salt"] = cache_salt
    system_prompt = settings.get("system_prompt")
    if not isinstance(system_prompt, str) or not system_prompt.strip():
        system_prompt = None
    fixed = turn.metadata.get("dataset_output_policy") == "fixed"
    natural = turn.metadata.get("dataset_output_policy") == "natural"
    if natural and extra.get("ignore_eos") is True:
        raise ValueError("natural output conflicts with ignore_eos")
    if fixed:
        if (
            any(extra.get(key) for key in ("stop", "stop_token_ids"))
            or extra.get("ignore_eos") is False
        ):
            raise ValueError("fixed output conflicts with explicit stop conditions")
        parameters["ignore_eos"] = True
    parameters = merge_extra_body(parameters, extra)

    def body(spec):
        parameters = spec.parameters
        effective = parameters.get("max_tokens")
        if "max_completion_tokens" in parameters:
            raise ValueError("request parameters must use max_tokens for the output target")
        if isinstance(effective, bool) or not isinstance(effective, int) or effective <= 0:
            raise ValueError("request max_tokens must be a positive integer")
        if fixed and (effective != max_tokens or parameters.get("ignore_eos") is not True):
            raise ValueError("request parameters violate the fixed output contract")
        if natural and parameters.get("ignore_eos") is True:
            raise ValueError("request parameters violate the natural output contract")
        effective_stream = parameters.get("stream")
        if not isinstance(effective_stream, bool):
            raise TypeError("request stream must be a boolean")
        spec.streaming = effective_stream
        if effective_stream:
            parameters["stream_options"] = {"include_usage": True}
        metadata = {}
        if cache_salt is not None:
            metadata["cache_salt_applied"] = True
            metadata["cache_phase"] = "warmup" if value.session.metadata.get("warmup") else "formal"
            metadata["cache_cycle"] = value.session.metadata.get("cycle", 0)
        record, fingerprint = _trial_fingerprint(settings, value.session.metadata, spec.url, parameters)
        if record is not None:
            metadata.update(record)
        metadata["execution_fingerprint"] = fingerprint
        merge_out = []
        body = _build_body(parameters, value, bool(extra), system_prompt, merge_out)
        try:
            profile = apply_system_profile(request_profile(
                value, parameters, body.content_length,
                "salt_sent" if cache_salt else "disabled",
            ), merge_out[0] if merge_out else None)
            spec.request_facts = TurnRequestFacts(effective, metadata, profile)
            return body
        except BaseException:
            body.release()
            raise

    async def prepare_body(spec):
        # Snapshot splicing does not parse, copy or scan the body. Only bounded
        # request parameters and already prepared profiles are processed here.
        if turn.context_mode == "snapshot" and not extra:
            return body(spec)
        return await asyncio.to_thread(body, spec)

    return HttpRequestSpec(
        str(settings["base_url"]).rstrip("/")
        + str(settings.get("endpoint", "/v1/chat/completions")),
        parameters,
        prepare_body,
        headers,
        streaming=stream,
    )


def _trial_fingerprint(settings, session_metadata, url, parameters):
    """Hash the trial once. Frozen settings stay uncached so each call recomputes."""
    if isinstance(settings, dict) and "_execution_fingerprint" in settings:
        return settings.get("_tool_content_record"), settings["_execution_fingerprint"]
    record = tool_content_record(session_metadata)
    fingerprint = execution_fingerprint(
        url, parameters, cache_salt_enabled=settings.get("cache_salt_enabled", False), tool_content=record,
    )
    if isinstance(settings, dict):
        settings["_tool_content_record"] = record
        settings["_execution_fingerprint"] = fingerprint
    return record, fingerprint


def _snapshot_body(
    parameters: Mapping[str, object],
    snapshot: PayloadRef,
    payloads: BlobStore,
    check_collision: bool = False,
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
        if check_collision and (collision := orjson.loads(value).keys() & parameters.keys()):
            raise ValueError(f"extra_body conflicts with dataset fields: {', '.join(sorted(collision))}")
        inner = value[1:-1]
        return PreparedBody(
            (prefix, inner, b"}"),
            len(prefix) + len(inner) + 1,
        )
    finally:
        value.release()


def _release_views(segments) -> None:
    for segment in segments:
        if isinstance(segment, memoryview):
            segment.release()


def _build_body(parameters, value, check_collision=False, system_prompt=None, merge_out=None):
    turn = value.turn
    if turn.context_mode == "snapshot":
        if system_prompt:
            raise ValueError(VERBATIM_SYSTEM_PROMPT_ERROR)
        return _snapshot_body(parameters, turn.request_payload_ref, value.payloads, check_collision)
    messages = attempt_message_segments(value)
    dropped = ()
    try:
        if system_prompt:
            merge = merge_system_prompt(messages, system_prompt)
            dropped = merge.dropped
            messages = merge.messages
            if merge_out is not None:
                merge_out.append(merge)
        return _request_body(parameters, messages)
    except BaseException:
        _release_views(messages)
        raise
    finally:
        _release_views(dropped)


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
