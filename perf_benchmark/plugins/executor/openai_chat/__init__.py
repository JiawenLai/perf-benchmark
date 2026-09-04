import base64
from copy import deepcopy
from dataclasses import replace
import hmac
import secrets

from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.executor.openai_chat.request import build_chat_request
from perf_benchmark.plugins.executor.openai_chat.response import ChatDecoder
from perf_benchmark.runtime.http_executor import HttpExecutorPlugin


@register_plugin(
    stage="executor", name="openai-chat", description="OpenAI-compatible chat protocol"
)
class OpenAIChatExecutor(HttpExecutorPlugin):
    def __init__(self):
        self._cache_salt_key = secrets.token_bytes(32)

    async def create_runtime(self, trial, ctx):
        settings = deepcopy(ctx.settings)
        parameters = deepcopy(trial.parameters.get("request_parameters", {}))
        cache_salt_on_cycle = settings.get("cache_salt_on_cycle", True)
        if not isinstance(cache_salt_on_cycle, bool):
            raise TypeError("cache_salt_on_cycle must be a boolean")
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
        return await super().create_runtime(trial, replace(ctx, settings=settings))

    def build_request(self, turn, history, options, ctx):
        cycle = options["session"].metadata.get("cycle", 0)
        if options["settings"].get("cache_salt_on_cycle", True) and cycle >= 1:
            value = str(options["session"].id).encode()
            digest = hmac.digest(self._cache_salt_key, value, "sha256")
            options = {
                **options,
                "cache_salt": base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii"),
            }
        return build_chat_request(turn, history, options, ctx)

    def create_decoder(self, request):
        return ChatDecoder(request.mode, request.retain_output)


__all__ = ["OpenAIChatExecutor"]
