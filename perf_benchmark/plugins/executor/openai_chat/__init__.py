import asyncio
import orjson
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from perf_benchmark.pipeline.contracts.executor import ExecutorTrial
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.executor.openai_chat.cache_prefix import chat_prefix_renderer, chat_prefix_runtime
from perf_benchmark.plugins.executor.openai_chat.qwen_mid_system import MODE_RENDER, parse_mode
from perf_benchmark.plugins.executor.openai_chat.request import build_chat_request
from perf_benchmark.plugins.executor.openai_chat.system_prompt import (
    parse_system_prompt_settings,
    reject_verbatim_system_prompt,
    resolve_system_prompt,
)
from perf_benchmark.runtime.http.request import HttpRequestPlugin, validate_api_keys, validate_cache_isolation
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
    positive_int(parsed.get("max_tokens"), "max_tokens", optional=True)
    parse_system_prompt_settings(parsed)
    parse_mode(parsed)
    return parsed


def _parameters(value):
    positive_int(value.get("max_tokens"), "request_parameters.max_tokens", optional=True)


@register_plugin(
    stage="executor",
    name="openai-chat",
    description="OpenAI-compatible chat protocol",
    settings_parser=validate,
)
class OpenAIChatExecutor(HttpRequestPlugin):
    snapshot_kind = "chat"
    snapshot_stream_usage = True
    validate_request_parameters = staticmethod(_parameters)
    supports_start_notifications = True

    async def create_runtime(self, trial, ctx):
        return _ChatRuntime(
            self, self.settings_for_trial(trial, ctx), ctx.cancellation, 'openai-chat', ctx.quality_capture,
        )

    def cache_prefix_renderer(self, trial, tokens):
        return chat_prefix_renderer(self, trial, tokens)

    async def create_cache_prefix_runtime(self, trial, ctx):
        return chat_prefix_runtime(self, trial, ctx)

    def bind_run_paths(self, base_dir: Path) -> None:
        """Read system_prompt_file once, before dataset load."""
        self._run_base_dir = base_dir
        self._system_prompt_ready = False
        self.resolved_system_prompt()

    def resolved_system_prompt(self) -> str | None:
        if getattr(self, "_system_prompt_ready", False):
            return self._system_prompt_text
        self._system_prompt_text = resolve_system_prompt(
            self.settings, getattr(self, "_run_base_dir", None),
        )
        self._system_prompt_ready = True
        return self._system_prompt_text

    def validate_loaded_turns(self, context_modes) -> None:
        """Reject verbatim bodies before any request is admitted."""
        reject_verbatim_system_prompt(self.resolved_system_prompt(), context_modes)

    def snapshot_generated_fields(self, settings, fixed):
        names = super().snapshot_generated_fields(settings, fixed) | {"max_tokens"}
        if fixed:
            names.add("ignore_eos")
        return names

    def validate_snapshot_fields(self, settings, names, fields, mid_system):
        if mid_system and settings.get("qwen_mid_system") == MODE_RENDER:
            fields = fields - {"chat_template", "chat_template_kwargs"}
        super().validate_snapshot_fields(settings, names, fields, mid_system)

    def settings_for_trial(self, trial: ExecutorTrial, ctx=None):
        settings = super().settings_for_trial(trial, ctx)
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
