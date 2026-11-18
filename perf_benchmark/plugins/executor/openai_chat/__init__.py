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
    "aisbench_tokenizer_path",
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
    if "aisbench_tokenizer_path" in parsed:
        path = parsed["aisbench_tokenizer_path"]
        if not isinstance(path, str) or not path.strip():
            raise ValueError("aisbench_tokenizer_path must be a non-empty local directory path")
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
        tokenizer = None
        if ctx.capture_response_frames and (path := self.settings.get("aisbench_tokenizer_path")):
            from .reference_tokens import ReferenceTokenizer
            if getattr(self, "_reference_tokenizer", None) is None:
                base = getattr(self, "_run_base_dir", Path("."))
                self._reference_tokenizer = await asyncio.to_thread(ReferenceTokenizer, base / Path(path).expanduser())
            tokenizer = self._reference_tokenizer
        return _ChatRuntime(
            self, self.settings_for_trial(trial), ctx.cancellation, 'openai-chat', ctx.quality_capture,
            capture_response_frames=ctx.capture_response_frames, reference_tokenizer=tokenizer,
        )

    def cache_prefix_renderer(self, trial, tokens):
        return chat_prefix_renderer(self, trial, tokens)

    async def create_cache_prefix_runtime(self, trial, ctx):
        return chat_prefix_runtime(self, trial, ctx)

    def bind_run_paths(self, base_dir: Path) -> None:
        """Read system_prompt_file once, before dataset load."""
        self._run_base_dir = base_dir
        self._reference_tokenizer = None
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

    def settings_for_trial(self, trial: ExecutorTrial):
        settings = thaw_snapshot(self.settings)
        parameters = thaw_snapshot(trial.request_parameters)
        validate_extra_body(parameters, owned={
            "messages", "model", "stream", "max_tokens", "max_completion_tokens",
            "cache_salt", "cache_isolation", "stream_options",
        })
        settings["extra_body"] = {**settings["extra_body"], **parameters}
        settings["_trial_id"] = trial.id
        settings["system_prompt"] = self.resolved_system_prompt()
        return settings

    def build_request(self, value, settings):
        return build_chat_request(value, settings, self.request_headers(settings, value),
                                  self.cache_salt(value, settings), self.cache_marker(value, settings))


__all__ = ["OpenAIChatExecutor"]


class _ChatRuntime(RustHttpExecutorRuntime):
    def __init__(self, *args, reference_tokenizer=None, **kwargs):
        super().__init__(*args, capture_response_text=reference_tokenizer is not None, **kwargs)
        self.reference_tokenizer = reference_tokenizer
        self._pending_predictions = {}

    async def _retokenize_response(self, prepared, prediction, *, usage, status):
        request = prepared.input
        session_id, turn_id = request.session.id, request.turn.id
        previous_turn, parts, previous_usage = self._pending_predictions.pop(session_id, (turn_id, [], {}))
        if previous_turn != turn_id:
            parts = []
            previous_usage = {}
        effective_usage = previous_usage if usage is None else usage
        if prediction is None:
            # A lost prefix cannot be recovered by tokenizing a later suffix.
            parts = None
        elif parts is not None:
            parts.append(prediction)
        if status != "succeeded":
            if status == "failed" and self._close_task is None:
                # A retry in this Session can reuse the same upstream RequestOutput.
                self._pending_predictions[session_id] = (turn_id, parts, effective_usage)
            return None
        need_input = not effective_usage.get("prompt_tokens")
        need_output = parts is not None and not effective_usage.get("completion_tokens")
        if not (need_input or need_output):
            return None
        def count():
            combined = ("".join(r for r, _ in parts), "".join(c for _, c in parts)) if need_output else ("", "")
            return self.reference_tokenizer.count(prepared.body.segments, combined,
                                                  need_input=need_input, need_output=need_output)
        return await asyncio.to_thread(count)

    async def close_session(self, session_id):
        self._pending_predictions.pop(session_id, None)
        await super().close_session(session_id)

    async def _close(self):
        try:
            await super()._close()
        finally:
            self._pending_predictions.clear()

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
