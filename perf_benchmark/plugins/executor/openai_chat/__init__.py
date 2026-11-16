import asyncio
import orjson
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from perf_benchmark.core.models import thaw_snapshot
from perf_benchmark.pipeline.contracts.executor import ExecutorTrial
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.executor.openai_chat.cache_prefix import chat_prefix_renderer, chat_prefix_runtime
from perf_benchmark.plugins.executor.openai_chat.qwen_mid_system import parse_mode
from perf_benchmark.plugins.executor.openai_chat.request import build_chat_request
from perf_benchmark.plugins.executor.openai_chat.system_prompt import (
    parse_system_prompt_settings,
    reject_verbatim_system_prompt,
    resolve_system_prompt,
)
from perf_benchmark.runtime.http.request import HttpRequestPlugin
from perf_benchmark.runtime.http.request import validate_api_keys, validate_cache_isolation, validate_extra_body
from perf_benchmark.core.validation import positive_int, validate_extra_headers
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.pipeline.contracts.normalization import message_profile


_SETTING_KEYS = {
    "base_url",
    "model",
    "endpoint",
    "extra_headers",
    "api_keys",
    "api_key_sampling",
    "stream",
    "timeout_seconds",
    "extra_body",
    "max_tokens",
    "cache_isolation",
    "connection_scope",
    "verify_ssl",
    "system_prompt",
    "system_prompt_file",
    "qwen_mid_system",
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
    ):
        value = parsed.setdefault(name, default)
        if not isinstance(value, str) or not value:
            raise TypeError(f"{name} must be a non-empty string")
    for name, default in (("stream", True), ("verify_ssl", False)):
        value = parsed.setdefault(name, default)
        if not isinstance(value, bool):
            raise TypeError(f"{name} must be a boolean")
    timeout = parsed.setdefault("timeout_seconds", 300.0)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("timeout_seconds must be positive")
    validate_extra_headers(parsed.setdefault("extra_headers", {}))
    validate_api_keys(parsed)
    validate_cache_isolation(parsed)
    validate_extra_body(parsed.setdefault("extra_body", {}), owned={
        "messages", "model", "stream", "max_tokens", "max_completion_tokens",
        "cache_salt", "cache_isolation", "stream_options",
    })
    positive_int(parsed.get("max_tokens"), "max_tokens", optional=True)
    parse_system_prompt_settings(parsed)
    parse_mode(parsed)
    return parsed


@register_plugin(
    stage="executor",
    name="openai-chat",
    description="OpenAI-compatible chat protocol",
    settings_parser=validate,
)
class OpenAIChatExecutor(HttpRequestPlugin):
    supports_start_notifications = True

    async def create_runtime(self, trial, ctx):
        return _ChatRuntime(
            self, self.settings_for_trial(trial), ctx.cancellation, 'openai-chat', ctx.quality_capture,
        )

    def cache_prefix_renderer(self, trial, tokens):
        return chat_prefix_renderer(self, trial, tokens)

    async def create_cache_prefix_runtime(self, trial, ctx):
        return chat_prefix_runtime(self, trial, ctx)

    def bind_run_paths(self, base_dir: Path) -> None:
        """Read system_prompt_file once, before dataset load."""
        self._system_prompt_base = base_dir
        self._system_prompt_ready = False
        self.resolved_system_prompt()

    def resolved_system_prompt(self) -> str | None:
        if getattr(self, "_system_prompt_ready", False):
            return self._system_prompt_text
        self._system_prompt_text = resolve_system_prompt(
            self.settings, getattr(self, "_system_prompt_base", None),
        )
        self._system_prompt_ready = True
        return self._system_prompt_text

    def validate_loaded_turns(self, context_modes) -> None:
        """Reject verbatim bodies before any request is admitted."""
        reject_verbatim_system_prompt(self.resolved_system_prompt(), context_modes)

    def settings_for_trial(self, trial: ExecutorTrial):
        settings = thaw_snapshot(self.settings)
        parameters = thaw_snapshot(trial.request_parameters)
        validate_extra_body(parameters, owned={
            "messages", "model", "stream", "max_tokens", "max_completion_tokens",
            "cache_salt", "cache_isolation", "stream_options",
        })
        settings["extra_body"] = {**settings["extra_body"], **parameters}
        settings["_trial_id"] = trial.id
        if trial.preparation_base_url is not None:
            settings["base_url"] = trial.preparation_base_url
        settings["system_prompt"] = self.resolved_system_prompt()
        return settings

    def build_request(self, value, settings):
        return build_chat_request(value, settings, self.request_headers(settings, value),
                                  self.cache_salt(value, settings), self.cache_marker(value, settings))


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
