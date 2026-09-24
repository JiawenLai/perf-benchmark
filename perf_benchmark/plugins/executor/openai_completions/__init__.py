"""Text completions; snapshots pass through the existing mmap/Rust path."""

from dataclasses import replace
from collections.abc import Mapping
from urllib.parse import urlsplit
import os

import orjson

from perf_benchmark.core.models import thaw_snapshot
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.core.validation import positive_number, positive_int
from perf_benchmark.pipeline.contracts.executor import TurnRequestFacts
from perf_benchmark.plugins import register_plugin
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.runtime.http.request import PreparedBody, HttpRequestPlugin, HttpRequestSpec


def validate(settings):
    parsed = dict(settings)
    if unknown := set(parsed) - {"base_url", "model", "headers", "api_key_env", "stream",
                                "timeout_seconds", "request_defaults", "connection_scope", "verify_ssl", "cache_salt_enabled"}:
        raise ValueError(f"unknown openai-completions settings: {sorted(unknown)}")
    for key in ("base_url", "model"):
        if not isinstance(parsed.get(key), str) or not parsed[key]:
            raise ValueError(f"{key} is required")
    url = urlsplit(parsed["base_url"])
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("base_url must be an HTTP URL without credentials, query or fragment")
    if parsed.setdefault("connection_scope", "session") not in {"session", "request", "trial"}:
        raise ValueError("invalid connection_scope")
    for key, default in (("stream", True), ("verify_ssl", False), ("cache_salt_enabled", False)):
        if not isinstance(parsed.setdefault(key, default), bool):
            raise ValueError(f"{key} must be boolean")
    positive_number(parsed.setdefault("timeout_seconds", 300.0), "timeout_seconds")
    headers = parsed.setdefault("headers", {})
    if not isinstance(headers, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in headers.items()):
        raise ValueError("headers must contain strings")
    if not isinstance(parsed.setdefault("api_key_env", "PERF_TARGET_API_KEY"), str) or not parsed["api_key_env"]:
        raise ValueError("api_key_env must be a nonempty string")
    _parameters(parsed.setdefault("request_defaults", {}))
    return parsed


def _parameters(parameters):
    if not isinstance(parameters, dict):
        raise ValueError("request parameters must be an object")
    if set(parameters) & {"prompt", "messages", "model", "stream", "max_completion_tokens"}:
        raise ValueError("prompt/model/stream are owned by the completions input/settings")
    if set(parameters) & {"cache_salt", "cache_salt_enabled"}:
        raise ValueError("cache_salt is managed by the Executor")
    if any(type(parameters.get(key, 1)) is not int or parameters.get(key, 1) != 1 for key in ("n", "best_of")) or parameters.get("echo", False) is not False:
        raise ValueError("completions requires n=best_of=1 and echo=false")
    if parameters.get("ignore_eos", True) is not True or any(parameters.get(k) for k in ("stop", "stop_token_ids")):
        raise ValueError("fixed output requires ignore_eos and no stop conditions")
    if "max_tokens" in parameters:
        positive_int(parameters["max_tokens"], "max_tokens")
    for key in ("temperature", "top_p"):
        if key in parameters:
            positive_number(parameters[key], key, allow_zero=True)
    options = parameters.get("stream_options", {})
    if not isinstance(options, dict) or options.get("include_usage", True) is not True:
        raise ValueError("stream_options must include usage")


@register_plugin(stage="executor", name="openai-completions",
                 description="OpenAI text completions with fixed output targets", settings_parser=validate)
class OpenAICompletionsExecutor(HttpRequestPlugin):
    supports_start_notifications = True

    async def create_runtime(self, trial, ctx):
        return RustHttpExecutorRuntime(self, self.settings_for_trial(trial), ctx.cancellation,
                                     'openai-completions')

    def settings_for_trial(self, trial):
        settings = thaw_snapshot(self.settings)
        overrides = thaw_snapshot(trial.request_parameters)
        assert isinstance(overrides, Mapping)
        parameters = {**settings["request_defaults"], **overrides}
        _parameters(parameters)
        settings["request_defaults"] = parameters
        settings["_trial_id"] = trial.id
        return settings

    def build_request(self, value, settings):
        turn = value.turn
        if turn.input_kind != "completion" or turn.context_mode != "snapshot":
            raise ValueError("openai-completions requires a text completion snapshot")
        parameters = dict(settings["request_defaults"])
        maximum = turn.requested_output_tokens
        if maximum is None:
            maximum = parameters.get("max_tokens")
        positive_int(maximum, "requested_output_tokens")
        parameters.update(model=settings["model"], stream=settings["stream"], max_tokens=maximum, ignore_eos=True)
        if salt := self.cache_salt(value, settings):
            parameters["cache_salt"] = salt
        if settings["stream"]:
            parameters["stream_options"] = {**parameters.get("stream_options", {}), "include_usage": True}
        else:
            parameters.pop("stream_options", None)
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
                    raise ValueError("completion snapshot must be a JSON object containing prompt")
                prefix, inner = encoded[:-1] + b",", payload[1:-1]
                result = PreparedBody((prefix, inner, b"}"), len(prefix) + len(inner) + 1)
            finally:
                payload.release()
            profile = replace(turn.profile or RequestProfile(), model=settings["model"],
                              stream=settings["stream"], max_tokens=maximum, context_mode="snapshot",
                              temperature=parameters.get("temperature"), top_p=parameters.get("top_p"),
                              body_bytes=result.content_length, cache_isolation="salt_sent" if "cache_salt" in parameters else "disabled")
            metadata = ({"cache_salt_applied": True, "cache_phase": "warmup" if value.session.metadata.get("warmup") else "formal",
                         "cache_cycle": value.session.metadata.get("cycle", 0)} if "cache_salt" in parameters else {})
            spec.request_facts = TurnRequestFacts(maximum, metadata, profile)
            return result

        return HttpRequestSpec(settings["base_url"].rstrip("/") + "/v1/completions", parameters, body,
                               headers, streaming=settings["stream"],
                               response_expectations={"output_tokens": maximum})
