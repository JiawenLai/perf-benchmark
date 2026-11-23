from __future__ import annotations

import asyncio
from dataclasses import replace

from collections.abc import Mapping
import orjson

from perf_benchmark import _native
from perf_benchmark.pipeline.preparation.payloads import BlobStore, PayloadRef
from perf_benchmark.pipeline.contracts.executor import TurnRequestFacts
from perf_benchmark.plugins.executor.openai_chat.content import attempt_message_segments
from perf_benchmark.plugins.executor.openai_chat.profiles import request_profile
from perf_benchmark.plugins.executor.openai_chat.qwen_mid_system import (
    MODE_RENDER, apply_to_parameters,
)
from perf_benchmark.plugins.executor.openai_chat.system_prompt import (
    VERBATIM_SYSTEM_PROMPT_ERROR,
    apply_system_profile,
    merge_system_prompt,
)
from perf_benchmark.runtime.http.request import PreparedBody, HttpRequestSpec
from perf_benchmark.runtime.http.request import (
    cache_phase, encode_request_parameters, execution_fingerprint, json_prefix_segments, merge_request_parameters,
    needs_snapshot_collision_check, require_disjoint_request_fields, tool_content_record,
)

_MAX_INLINE_PARAMETERS_BYTES = 64 * 1024


def build_chat_request(value, settings, headers, cache_salt=None, marker=None):
    turn = value.turn
    if turn.input_kind != "chat":
        raise TypeError(f"openai-chat requires chat input, got {turn.input_kind}")
    if not settings.get("base_url") or not settings.get("model"):
        raise ValueError("base_url and model are required")
    extra = settings.get("request_parameters", {})
    max_tokens = turn.requested_output_tokens
    if max_tokens is None:
        max_tokens = settings.get("max_tokens")
    server_default_budget = "max_tokens" in extra and extra["max_tokens"] is None
    request_budget = extra.get("max_tokens", max_tokens)
    if not server_default_budget and (
        isinstance(request_budget, bool) or not isinstance(request_budget, int) or request_budget <= 0
    ):
        raise ValueError(
            f"{turn.id}: requested_output_tokens or executor.max_tokens required"
        )
    stream = bool(settings.get("stream", True))
    parameters = {"model": settings["model"]}
    if "max_tokens" not in extra:
        parameters["max_tokens"] = request_budget
    parameters["stream"] = stream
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
            or extra.get("ignore_eos", True) is not True
        ):
            raise ValueError("fixed output conflicts with explicit stop conditions")
        if "ignore_eos" not in extra:
            parameters["ignore_eos"] = True
    parameters = merge_request_parameters(parameters, extra)
    render_mid_system = settings.get("qwen_mid_system") == MODE_RENDER
    check_collision = needs_snapshot_collision_check(settings, value)
    encoded_parameters = settings.get("_encoded_request_parameters")

    def body(spec):
        parameters = spec.parameters
        effective = parameters.get("max_tokens")
        if "max_completion_tokens" in parameters:
            raise ValueError("request parameters must use max_tokens for the output target")
        if fixed and (
            effective is None or effective != max_tokens or parameters.get("ignore_eos") is not True
        ):
            raise ValueError("request parameters violate the fixed output contract")
        if not (server_default_budget and "max_tokens" in parameters and effective is None) and (
            isinstance(effective, bool) or not isinstance(effective, int) or effective <= 0
        ):
            raise ValueError("request max_tokens must be a positive integer or an explicit null")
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
            metadata["cache_phase"] = cache_phase(value)
            metadata["cache_cycle"] = value.session.metadata.get("cycle", 0)
        if marker:
            metadata["cache_marker_applied"] = True
        merge_out = []
        audit_out = []
        # Mid-system injection varies per request, so its fingerprint is not cached.
        if not render_mid_system:
            record, fingerprint = _trial_fingerprint(
                settings, value.session.metadata, spec.url, parameters,
            )
        body = _build_body(
            parameters, value, check_collision, system_prompt, merge_out, marker,
            render_mid_system, audit_out, encoded_parameters,
        )
        if render_mid_system:
            record = tool_content_record(value.session.metadata)
            fingerprint = execution_fingerprint(
                spec.url, parameters,
                cache_isolation=settings.get("cache_isolation", "none"),
                tool_content=record,
            )
        if record is not None:
            metadata.update(record)
        metadata["execution_fingerprint"] = fingerprint
        if audit_out:
            metadata["qwen_mid_system"] = audit_out[0]
        try:
            profile = apply_system_profile(request_profile(
                value, parameters, body.content_length,
                "first_turn_prefix_sent" if marker else "salt_sent" if cache_salt else "disabled",
            ), merge_out[0] if merge_out else None)
            if marker and profile.text_chars is not None:
                profile = replace(profile, text_chars=profile.text_chars + len(marker))
            spec.request_facts = TurnRequestFacts(effective, metadata, profile)
            return body
        except BaseException:
            body.release()
            raise

    async def prepare_body(spec):
        # Preflighted snapshots only splice encoded parameters and the mmap view.
        if (
            turn.context_mode == "snapshot" and not check_collision and not marker and not render_mid_system
        ):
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
        url, parameters, cache_isolation=settings.get("cache_isolation", "none"), tool_content=record,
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
    marker: str | None = None,
    encoded_snapshot: bytes | None = None,
    encoded_parameters=None,
) -> PreparedBody:
    encoded = encode_request_parameters(parameters, encoded_parameters)
    if len(encoded) > _MAX_INLINE_PARAMETERS_BYTES:
        raise ValueError("inline request parameters exceed 64 KiB")
    prefix = b"{" if encoded == b"{}" else encoded[:-1] + b","
    release_view = encoded_snapshot is None
    value = payloads.view(snapshot) if release_view else memoryview(encoded_snapshot)
    try:
        if len(value) < 2 or value[0] != ord("{") or value[-1] != ord("}"):
            raise ValueError("snapshot payload must be a JSON object")
        if check_collision:
            require_disjoint_request_fields(parameters, orjson.loads(value).keys())
        if marker:
            offset = _native.first_turn_prefix_offset("openai-chat", value)
            with value[1:-1] as inner:
                pieces = json_prefix_segments(inner, None if offset is None else offset - 1, marker)
        else:
            pieces = (value[1:-1],)
        segments = (prefix, *pieces, b"}")
        return PreparedBody(segments, sum(map(len, segments)))
    finally:
        if release_view:
            value.release()


def _adapt_snapshot(parameters, value, audit_out, check_collision):
    view = value.payloads.view(value.turn.request_payload_ref)
    try:
        raw = bytes(view)
    finally:
        view.release()
    request = orjson.loads(raw)
    if not isinstance(request, dict):
        raise ValueError("qwen_mid_system requires a JSON object snapshot")
    audit = apply_to_parameters(parameters, request)
    if check_collision:
        require_disjoint_request_fields(parameters, request.keys())
    if audit is None:
        return None
    if audit_out is not None:
        audit_out.append(audit)
    if audit["body_rewrite"] == "none":
        return None
    return orjson.dumps(request)


def _adapt_segments(parameters, messages, audit_out):
    parsed = []
    for segment in messages:
        message = orjson.loads(bytes(segment))
        if not isinstance(message, dict):
            raise ValueError("qwen_mid_system requires object messages")
        parsed.append(message)
    audit = apply_to_parameters(parameters, {"messages": parsed})
    if audit is None:
        return
    if audit["body_rewrite"] != "none":
        raise RuntimeError("structured messages have no chat_template envelope")
    if audit_out is not None:
        audit_out.append(audit)


def _release_views(segments) -> None:
    for segment in segments:
        if isinstance(segment, memoryview):
            segment.release()


def _build_body(
    parameters, value, check_collision=False, system_prompt=None, merge_out=None, marker=None,
    render_mid_system=False, audit_out=None, encoded_parameters=None,
):
    turn = value.turn
    if turn.context_mode == "snapshot":
        if system_prompt:
            raise ValueError(VERBATIM_SYSTEM_PROMPT_ERROR)
        encoded_snapshot = _adapt_snapshot(parameters, value, audit_out, check_collision) if render_mid_system else None
        return _snapshot_body(
            parameters, turn.request_payload_ref, value.payloads, check_collision and not render_mid_system,
            marker, encoded_snapshot, encoded_parameters,
        )
    messages = attempt_message_segments(value)
    dropped = ()
    try:
        if system_prompt:
            merge = merge_system_prompt(messages, system_prompt)
            dropped = merge.dropped
            messages = merge.messages
            if merge_out is not None:
                merge_out.append(merge)
        if render_mid_system:
            _adapt_segments(parameters, messages, audit_out)
        return _request_body(parameters, messages, marker, encoded_parameters)
    except BaseException:
        _release_views(messages)
        raise
    finally:
        _release_views(dropped)


def _request_body(
    parameters: Mapping[str, object],
    messages: tuple[bytes | memoryview, ...],
    marker: str | None = None,
    encoded_parameters=None,
) -> PreparedBody:
    encoded = encode_request_parameters(parameters, encoded_parameters)
    if len(encoded) > _MAX_INLINE_PARAMETERS_BYTES:
        raise ValueError("inline request parameters exceed 64 KiB")
    prefix = b'{"messages":[' if encoded == b"{}" else encoded[:-1] + b',"messages":['
    suffix = b"]}"
    segments: list[bytes | memoryview] = [prefix]
    target = None
    if marker:
        for index, value in enumerate(messages):
            offset = _native.first_turn_prefix_offset("openai-chat", value, message_only=True)
            if offset is not None:
                target = index, offset
                break
        if target is None:
            raise ValueError("first_turn_prefix requires a first user text")
    for index, value in enumerate(messages):
        if index:
            segments.append(b",")
        if target is not None and index == target[0]:
            with memoryview(value) as view:
                segments.extend(json_prefix_segments(view, target[1], marker))
            if isinstance(value, memoryview):
                value.release()
        else:
            segments.append(value)
    segments.append(suffix)
    return PreparedBody(
        tuple(segments),
        sum(len(segment) for segment in segments),
    )
