"""Text completions; snapshots pass through the existing mmap/Rust path."""

import asyncio
from dataclasses import replace
from collections.abc import Mapping
from urllib.parse import urlsplit

import orjson

from perf_benchmark import _native
from perf_benchmark.core.models import thaw_snapshot
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.core.validation import positive_number, positive_int, validate_extra_headers
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial, TurnRequestFacts
from perf_benchmark.plugins import register_plugin
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.runtime.http.request import (PreparedBody, HttpRequestPlugin, HttpRequestSpec,
    cache_phase, execution_fingerprint, json_prefix_segments, merge_extra_body, tool_content_record,
    validate_api_keys, validate_cache_isolation, validate_extra_body)


def validate(settings):
    parsed = dict(settings)
    if unknown := set(parsed) - {"base_url", "model", "extra_headers", "api_keys", "api_key_sampling", "stream",
                                "timeout_seconds", "extra_body", "max_tokens", "connection_scope", "verify_ssl", "cache_isolation"}:
        raise ValueError(f"unknown openai-completions settings: {sorted(unknown)}")
    for key in ("base_url", "model"):
        if not isinstance(parsed.get(key), str) or not parsed[key]:
            raise ValueError(f"{key} is required")
    url = urlsplit(parsed["base_url"])
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("base_url must be an HTTP URL without credentials, query or fragment")
    if parsed.setdefault("connection_scope", "session") not in {"session", "request", "trial"}:
        raise ValueError("invalid connection_scope")
    for key, default in (("stream", True), ("verify_ssl", False)):
        if not isinstance(parsed.setdefault(key, default), bool):
            raise ValueError(f"{key} must be boolean")
    positive_number(parsed.setdefault("timeout_seconds", 300.0), "timeout_seconds")
    validate_extra_headers(parsed.setdefault("extra_headers", {}))
    validate_api_keys(parsed)
    validate_cache_isolation(parsed)
    positive_int(parsed.get("max_tokens"), "max_tokens", optional=True)
    _parameters(parsed.setdefault("extra_body", {}))
    return parsed


def _parameters(parameters):
    validate_extra_body(parameters, owned={"prompt", "messages", "model", "stream", "max_tokens",
        "max_completion_tokens", "cache_salt", "cache_isolation", "ignore_eos", "stream_options"})
    if any(type(parameters.get(key, 1)) is not int or parameters.get(key, 1) != 1 for key in ("n", "best_of")) or parameters.get("echo", False) is not False:
        raise ValueError("completions requires n=best_of=1 and echo=false")
    if any(parameters.get(k) for k in ("stop", "stop_token_ids")):
        raise ValueError("fixed output requires ignore_eos and no stop conditions")
    for key in ("temperature", "top_p"):
        if key in parameters:
            positive_number(parameters[key], key, allow_zero=True)


@register_plugin(stage="executor", name="openai-completions",
                 description="OpenAI text completions with fixed output targets", settings_parser=validate)
class OpenAICompletionsExecutor(HttpRequestPlugin):
    supports_start_notifications = True

    async def create_runtime(self, trial, ctx):
        return RustHttpExecutorRuntime(self, self.settings_for_trial(trial), ctx.cancellation,
                                     'openai-completions', ctx.quality_capture)

    def settings_for_trial(self, trial):
        settings = thaw_snapshot(self.settings)
        overrides = thaw_snapshot(trial.request_parameters)
        assert isinstance(overrides, Mapping)
        parameters = {**settings["extra_body"], **overrides}
        _parameters(parameters)
        settings["extra_body"] = parameters
        settings["_trial_id"] = trial.id
        if trial.preparation_base_url is not None:
            settings["base_url"] = trial.preparation_base_url
        return settings

    def build_cache_prefix(self, value: AttemptInput, trial: ExecutorTrial, token_count: int) -> bytes:
        turn = value.turn
        if turn.input_kind != "completion" or turn.context_mode != "snapshot":
            raise ValueError("token_prefix cache warmup requires a completion snapshot")
        if turn.extra_headers_payload_ref is not None:
            raise ValueError("token_prefix cache warmup does not support per-record headers")
        positive_int(token_count, "token_count")
        parameters = self.settings_for_trial(trial)["extra_body"]
        for key in ("truncate_prompt_tokens", "prompt_embeds", "suffix"):
            if key in parameters:
                raise ValueError(f"token_prefix cache warmup does not support {key}")
        if positive_int(parameters.get("min_tokens", 0), "min_tokens", allow_zero=True) > 1:
            raise ValueError("token_prefix cache warmup requires min_tokens <= 1")

        with value.payloads.view(turn.request_payload_ref) as payload:
            try:
                document = orjson.loads(payload)
            except orjson.JSONDecodeError:
                document = None
        prompt = document.get("prompt") if isinstance(document, dict) and len(document) == 1 else None
        if not isinstance(prompt, list) or not prompt or any(type(token) is not int or token < 0 for token in prompt):
            raise ValueError("token_prefix cache warmup requires a nonempty integer prompt array as the only field")
        if token_count >= len(prompt):
            raise ValueError("token_count must be less than the length of the prompt")
        return orjson.dumps({"prompt": prompt[:token_count]})

    def build_request(self, value, settings):
        turn = value.turn
        if turn.input_kind != "completion" or turn.context_mode != "snapshot":
            raise ValueError("openai-completions requires a text completion snapshot")
        extra = settings["extra_body"]
        maximum = turn.requested_output_tokens
        if maximum is None:
            maximum = settings.get("max_tokens")
        positive_int(maximum, "requested_output_tokens")
        parameters = dict(model=settings["model"], stream=settings["stream"], max_tokens=maximum, ignore_eos=True)
        if salt := self.cache_salt(value, settings):
            parameters["cache_salt"] = salt
        if settings["stream"]:
            parameters["stream_options"] = {"include_usage": True}
        parameters = merge_extra_body(parameters, extra)
        headers = self.request_headers(settings, value)
        marker = self.cache_marker(value, settings)

        def body(spec):
            encoded = orjson.dumps(spec.parameters)
            if len(encoded) > 65536:
                raise ValueError("inline request parameters exceed 64 KiB")
            payload = value.payloads.view(turn.request_payload_ref)
            try:
                if len(payload) < 2 or payload[0] != 123 or payload[-1] != 125:
                    raise ValueError("completion snapshot must be a JSON object containing prompt")
                if extra and (conflict := orjson.loads(payload).keys() & parameters.keys()):
                    raise ValueError(f"extra_body conflicts with dataset fields: {', '.join(sorted(conflict))}")
                prefix = encoded[:-1] + b","
                if marker:
                    # Integer-array prompts are tokenize-prompt ids. Never splice a text marker into them.
                    document = None
                    try:
                        document = orjson.loads(payload)
                    except orjson.JSONDecodeError:
                        document = None
                    prompt = document.get("prompt") if isinstance(document, dict) else None
                    if isinstance(prompt, list):
                        raise ValueError(
                            "first_turn_prefix requires a string prompt; "
                            "integer-array tokenize-prompt payloads are not stringified. "
                            "Use cache_isolation none for exact shared token IDs"
                        )
                    offset = _native.first_turn_prefix_offset("openai-completions", payload)
                    with payload[1:-1] as inner:
                        pieces = json_prefix_segments(inner, None if offset is None else offset - 1, marker)
                else:
                    pieces = (payload[1:-1],)
                segments = (prefix, *pieces, b"}")
                result = PreparedBody(segments, sum(map(len, segments)))
            finally:
                payload.release()
            try:
                profile = replace(turn.profile or RequestProfile(), model=settings["model"],
                                  stream=settings["stream"], max_tokens=maximum, context_mode="snapshot",
                                  temperature=parameters.get("temperature"), top_p=parameters.get("top_p"),
                                  body_bytes=result.content_length, cache_isolation="first_turn_prefix_sent" if marker else
                                  "salt_sent" if "cache_salt" in parameters else "disabled")
                if marker and profile.text_chars is not None:
                    profile = replace(profile, text_chars=profile.text_chars + len(marker))
                metadata = ({"cache_salt_applied": True, "cache_phase": cache_phase(value),
                             "cache_cycle": value.session.metadata.get("cycle", 0)} if "cache_salt" in parameters else {})
                if marker:
                    metadata["cache_marker_applied"] = True
                record = tool_content_record(value.session.metadata)
                if record is not None:
                    metadata = {**metadata, **record, "execution_fingerprint": execution_fingerprint(
                        spec.url, spec.parameters, cache_isolation=settings.get("cache_isolation", "none"),
                        tool_content=record)}
                spec.request_facts = TurnRequestFacts(maximum, metadata, profile)
                return result
            except BaseException:
                result.release()
                raise

        async def prepare_body(spec):
            if not extra and not marker:
                return body(spec)
            return await asyncio.to_thread(body, spec)

        return HttpRequestSpec(settings["base_url"].rstrip("/") + "/v1/completions", parameters, prepare_body,
                               headers, streaming=settings["stream"],
                               response_expectations={"output_tokens": maximum})
