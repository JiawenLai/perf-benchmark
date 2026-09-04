from copy import deepcopy
from dataclasses import replace

from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.executor.openai_chat.request import build_chat_request
from perf_benchmark.plugins.executor.openai_chat.response import ChatDecoder
from perf_benchmark.runtime.http_executor import HttpExecutorPlugin


@register_plugin(
    stage="executor", name="openai-chat", description="OpenAI-compatible chat protocol"
)
class OpenAIChatExecutor(HttpExecutorPlugin):
    async def create_runtime(self, trial, ctx):
        settings = deepcopy(ctx.settings)
        parameters = deepcopy(trial.parameters.get("request_parameters", {}))
        for name in ("model", "stream"):
            if name in parameters:
                settings[name] = parameters.pop(name)
        if not isinstance(settings.get("stream", True), bool):
            raise TypeError("request stream must be a boolean")
        settings["request_defaults"] = {**settings.get("request_defaults", {}), **parameters}
        return await super().create_runtime(trial, replace(ctx, settings=settings))

    def build_request(self, turn, history, options, ctx):
        return build_chat_request(turn, history, options, ctx)

    def create_decoder(self, request):
        return ChatDecoder(request.mode, request.retain_output)


__all__ = ["OpenAIChatExecutor"]
