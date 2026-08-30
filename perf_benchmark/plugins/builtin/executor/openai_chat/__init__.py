from __future__ import annotations

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry


class OpenAIChatExecutor:
    async def bind(self, run: Run, ctx: StageContext):
        settings = dict(ctx.settings)

        def factory():
            from perf_benchmark.plugins.builtin.executor.openai_chat.runtime import (
                OpenAIChatRuntime,
            )
            return OpenAIChatRuntime(settings)

        return factory


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        name="openai-chat",
        stage="executor",
        entrypoint=OpenAIChatExecutor,
        version="1",
        description="Bind a lazy OpenAI chat-completions runtime",
    ))


__all__ = ["OpenAIChatExecutor", "register"]
