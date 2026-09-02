from __future__ import annotations

import asyncio

from rich.console import Console

from perf_benchmark.core.lifecycle import EXPORTER_OUTPUT_COMPLETED
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import ResultReader
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.exporter.console.render import render_report


class ConsoleExporter:
    def __init__(self, console: Console | None = None) -> None:
        self._console = console

    async def export(
        self,
        run_id: str,
        results: ResultReader,
        ctx: StageContext,
    ) -> None:
        console = self._console
        if console is None:
            terminal = Console()
            console = Console(width=max(terminal.size.width, 140))
        await asyncio.to_thread(render_report, console, run_id, results)
        await ctx.events.emit(
            EXPORTER_OUTPUT_COMPLETED,
            stage="exporter",
            data={"stream": "stdout", "format": "rich-table"},
        )


def register(registry: StageRegistry) -> None:
    registry.register(
        PluginSpec(
            "console",
            "exporter",
            ConsoleExporter,
            "Render benchmark and sweep metric tables in the terminal",
        )
    )


__all__ = ["ConsoleExporter", "register"]
