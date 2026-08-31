from __future__ import annotations

from typing import Any

from perf_benchmark.pipeline.context import StageContext, TrialContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.executor.openai_chat.runtime import (
    OpenAIChatRuntime,
)


class OpenAIChatFactory:
    supported_payload_kinds = frozenset({"chat.messages-json-seq.v1"})

    def __init__(self, settings: dict[str, Any]) -> None:
        if not settings.get("base_url") or not settings.get("model"):
            raise ValueError("base_url and model are required")
        self.settings = dict(settings)

    async def create(self, trial, ctx: TrialContext) -> OpenAIChatRuntime:
        del trial, ctx
        return OpenAIChatRuntime(dict(self.settings))


class OpenAIChatExecutor:
    async def bind(self, run, ctx: StageContext) -> OpenAIChatFactory:
        del run
        return OpenAIChatFactory(dict(ctx.settings))


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openai-chat",
        "executor",
        OpenAIChatExecutor,
        "4",
        "Lazy per-Trial OpenAI-compatible chat runtime factory",
    ))


__all__ = [
    "OpenAIChatExecutor",
    "OpenAIChatFactory",
    "register",
]
