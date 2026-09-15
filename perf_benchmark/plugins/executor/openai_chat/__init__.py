import asyncio
import base64
import orjson
from copy import deepcopy
import hmac
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from perf_benchmark.core.models import thaw_snapshot
from perf_benchmark.pipeline.contracts.executor import ExecutorTrial
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.executor.openai_chat.request import build_chat_request
from perf_benchmark.runtime.http_executor import HttpRequestPlugin
from perf_benchmark.runtime.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.pipeline.contracts.normalization import message_profile


_SETTING_KEYS = {
    "base_url",
    "model",
    "endpoint",
    "headers",
    "api_key_env",
    "stream",
    "timeout_seconds",
    "request_defaults",
    "cache_salt_on_cycle",
    "connection_scope",
    "verify_ssl",
}


def validate(settings):
    if not isinstance(settings, dict):
        raise ValueError("executor settings must be an object")
    unknown = set(settings) - _SETTING_KEYS
    if unknown:
        raise ValueError(f"unknown openai-chat settings: {', '.join(sorted(unknown))}")
    parsed = deepcopy(settings)
    for name in ("base_url", "model"):
        if not isinstance(parsed.get(name), str) or not parsed[name]:
            raise ValueError(f"{name} is required")
    url = urlsplit(parsed["base_url"])
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError("base_url must be an absolute http or https URL")
    scope = parsed.setdefault("connection_scope", "session")
    if scope not in ("session", "request", "trial"):
        raise ValueError("connection_scope must be session, request or trial")
    for name, default in (
        ("endpoint", "/v1/chat/completions"),
        ("api_key_env", "PERF_TARGET_API_KEY"),
    ):
        value = parsed.setdefault(name, default)
        if not isinstance(value, str) or not value:
            raise TypeError(f"{name} must be a non-empty string")
    for name, default in (("stream", True), ("cache_salt_on_cycle", True), ("verify_ssl", False)):
        value = parsed.setdefault(name, default)
        if not isinstance(value, bool):
            raise TypeError(f"{name} must be a boolean")
    timeout = parsed.setdefault("timeout_seconds", 300.0)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("timeout_seconds must be positive")
    headers = parsed.setdefault("headers", {})
    if not isinstance(headers, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in headers.items()
    ):
        raise TypeError("headers must contain string keys and values")
    defaults = parsed.setdefault("request_defaults", {})
    if not isinstance(defaults, dict):
        raise TypeError("request_defaults must be an object")
    if "messages" in defaults or "max_completion_tokens" in defaults:
        raise ValueError("request_defaults must use max_tokens and must not contain messages")
    if "cache_salt" in defaults:
        raise ValueError("cache_salt is managed by cache_salt_on_cycle")
    return parsed


@register_plugin(
    stage="executor",
    name="openai-chat",
    description="OpenAI-compatible chat protocol",
    settings_parser=validate,
)
class OpenAIChatExecutor(HttpRequestPlugin):
    supports_start_notifications = True

    def __init__(self, settings):
        super().__init__(settings)
        self._cache_salt_key = secrets.token_bytes(32)

    async def create_runtime(self, trial, ctx):
        return _ChatRuntime(
            self, self.settings_for_trial(trial), ctx.cancellation, Path(__file__).with_name("rust"),
        )

    def settings_for_trial(self, trial: ExecutorTrial):
        settings = thaw_snapshot(self.settings)
        parameters = thaw_snapshot(trial.request_parameters)
        if "cache_salt_on_cycle" in parameters:
            raise ValueError("cache_salt_on_cycle is an Executor setting")
        if "cache_salt" in settings.get("request_defaults", {}) or "cache_salt" in parameters:
            raise ValueError("cache_salt is managed by cache_salt_on_cycle")
        for name in ("model", "stream"):
            if name in parameters:
                settings[name] = parameters.pop(name)
        if not isinstance(settings.get("stream", True), bool):
            raise TypeError("request stream must be a boolean")
        settings["request_defaults"] = {**settings.get("request_defaults", {}), **parameters}
        return settings

    def build_request(self, value, settings):
        cycle = value.session.metadata.get("cycle", 0)
        cache_salt = None
        if settings.get("cache_salt_on_cycle", True) and cycle >= 1:
            identity = str(value.session.id).encode()
            digest = hmac.digest(self._cache_salt_key, identity, "sha256")
            cache_salt = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return build_chat_request(value, settings, cache_salt)


__all__ = ["OpenAIChatExecutor"]


class _ChatRuntime(RustHttpExecutorRuntime):
    async def execute_attempt(self, prepared, signal):
        result = await super().execute_attempt(prepared, signal)
        if result.continuation_payload is not None:
            # Decode one retained assistant message once, after transport facts
            # are frozen. SessionRunner owns its body-free summary until close.
            result.continuation_profile = await asyncio.to_thread(
                _continuation_profile, result.continuation_payload)
        return result


def _continuation_profile(payload):
    return message_profile([orjson.loads(payload)])[0]
