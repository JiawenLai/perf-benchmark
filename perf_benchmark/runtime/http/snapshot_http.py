"""Segmented snapshot bodies and common HTTP configuration, without protocol policy."""

from collections.abc import Mapping
from dataclasses import replace
import os
from urllib.parse import urlsplit

import orjson

from perf_benchmark.core.models import thaw_snapshot
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.core.validation import positive_number
from perf_benchmark.pipeline.contracts.executor import TurnRequestFacts
from perf_benchmark.runtime.http.request import PreparedBody, HttpRequestSpec


def http_settings(settings, *, stream=False):
    parsed = dict(settings)
    allowed = {"base_url", "model", "headers", "api_key_env", "timeout_seconds", "request_defaults",
               "connection_scope", "verify_ssl", "cache_salt_enabled"} | ({"stream"} if stream else set())
    if unknown := set(parsed) - allowed:
        raise ValueError(f"unknown HTTP settings: {sorted(unknown)}")
    for key in ("base_url", "model"):
        if not isinstance(parsed.get(key), str) or not parsed[key]:
            raise ValueError(f"{key} is required")
    url = urlsplit(parsed["base_url"])
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("base_url must be an HTTP URL without credentials, query or fragment")
    if parsed.setdefault("connection_scope", "session") not in {"session", "request", "trial"}:
        raise ValueError("invalid connection_scope")
    if not isinstance(parsed.setdefault("verify_ssl", False), bool):
        raise ValueError("verify_ssl must be boolean")
    if not isinstance(parsed.setdefault("cache_salt_enabled", False), bool):
        raise ValueError("cache_salt_enabled must be boolean")
    if stream and not isinstance(parsed.setdefault("stream", True), bool):
        raise ValueError("stream must be boolean")
    positive_number(parsed.setdefault("timeout_seconds", 300.0), "timeout_seconds")
    headers = parsed.setdefault("headers", {})
    if not isinstance(headers, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in headers.items()):
        raise ValueError("headers must contain strings")
    if not isinstance(parsed.setdefault("api_key_env", "PERF_TARGET_API_KEY"), str) or not parsed["api_key_env"]:
        raise ValueError("api_key_env must be a nonempty string")
    if not isinstance(parsed.setdefault("request_defaults", {}), dict):
        raise ValueError("request_defaults must be an object")
    return parsed


def trial_settings(settings, trial, validate):
    result = thaw_snapshot(settings)
    overrides = thaw_snapshot(trial.request_parameters)
    assert isinstance(result, dict) and isinstance(overrides, Mapping)
    result["request_defaults"] = {**result["request_defaults"], **overrides}
    validate(result["request_defaults"])
    result["_trial_id"] = trial.id
    return result


def snapshot_request(value, settings, *, path, parameters, input_kind, expectations=None):
    turn = value.turn
    if turn.input_kind != input_kind or turn.context_mode != "snapshot":
        raise ValueError(f"{path} requires a {input_kind} snapshot")
    headers = dict(settings["headers"])
    if key := os.getenv(settings["api_key_env"]):
        headers.setdefault("Authorization", f"Bearer {key}")

    def body(spec):
        encoded = orjson.dumps(spec.parameters)
        if len(encoded) > 65536:
            raise ValueError("inline request parameters exceed 64 KiB")
        payload = value.payloads.view(turn.request_payload_ref)
        try:
            if len(payload) < 2 or payload[0] != 123 or payload[-1] != 125:
                raise ValueError("snapshot must be a JSON object")
            prefix, inner = encoded[:-1] + b",", payload[1:-1]
            result = PreparedBody((prefix, inner, b"}"), len(prefix) + len(inner) + 1)
        finally:
            payload.release()
        profile = replace(turn.profile or RequestProfile(), model=settings["model"],
                          stream=bool(parameters.get("stream", False)), context_mode="snapshot",
                          temperature=parameters.get("temperature"), top_p=parameters.get("top_p"),
                          max_tokens=parameters.get("max_output_tokens"), body_bytes=result.content_length,
                          cache_isolation="salt_sent" if "cache_salt" in parameters else "disabled")
        metadata = ({"cache_salt_applied": True, "cache_phase": "warmup" if value.session.metadata.get("warmup") else "formal",
                     "cache_cycle": value.session.metadata.get("cycle", 0)} if "cache_salt" in parameters else {})
        spec.request_facts = TurnRequestFacts(profile.max_tokens, metadata, profile)
        return result

    stream = bool(parameters.get("stream", False))
    return HttpRequestSpec(settings["base_url"].rstrip("/") + path, parameters, body, headers, streaming=stream,
                           response_expectations=expectations or {})
