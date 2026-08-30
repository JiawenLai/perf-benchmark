from __future__ import annotations

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry


class OpenAIChatExecutor:
    async def bind(self, run: Run, ctx: StageContext):
        del run
        from perf_benchmark.plugins.builtin.executor.openai_chat.runtime import OpenAIChatRuntime
        return OpenAIChatRuntime(dict(ctx.settings))


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openai-chat", "executor", OpenAIChatExecutor, "2",
        "Bind an OpenAI chat-completions runtime",
    ))


__all__ = ["OpenAIChatExecutor", "register"]
