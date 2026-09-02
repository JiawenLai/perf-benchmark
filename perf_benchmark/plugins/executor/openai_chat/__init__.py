from __future__ import annotations

from typing import Any

from perf_benchmark.pipeline.context import StageContext, TrialContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.executor.openai_chat.runtime import (
    OpenAIChatRuntime,
)


class OpenAIChatFactory:
    def __init__(self, settings: dict[str, Any]) -> None:
        if not settings.get("base_url") or not settings.get("model"):
            raise ValueError("base_url and model are required")
        self.settings = dict(settings)

    async def create(self, trial, ctx: TrialContext) -> OpenAIChatRuntime:
        del ctx
        concurrency = trial.parameters.get("concurrency")
        if not isinstance(concurrency, int) or isinstance(concurrency, bool):
            raise TypeError("Trial concurrency must be an integer")
        return OpenAIChatRuntime(dict(self.settings), concurrency)


class OpenAIChatExecutor:
    async def bind(self, run, ctx: StageContext) -> OpenAIChatFactory:
        del run
        return OpenAIChatFactory(dict(ctx.settings))


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openai-chat",
        "executor",
        OpenAIChatExecutor,
        "Lazy per-Trial OpenAI-compatible chat runtime factory",
    ))


__all__ = [
    "OpenAIChatExecutor",
    "OpenAIChatFactory",
    "register",
]
