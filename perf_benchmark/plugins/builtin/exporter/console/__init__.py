from __future__ import annotations

from perf_benchmark.core.lifecycle import EXPORTER_OUTPUT_COMPLETED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry


class ConsoleExporter:
    async def export(self, run: Run, ctx: StageContext) -> Run:
        print(
            f"run={run.id} status={run.status} trials={len(run.trials)} "
            f"sessions={len(run.sessions)} turns={len(run.turns)}"
        )
        print(
            "metrics "
            + " ".join(
                f"{name}={self._value(run, name, statistic)}"
                for name, statistic in (
                    ("workload_rps", "value"),
                    ("ttft", "p50"),
                    ("ttft", "p95"),
                    ("tpot", "p50"),
                    ("tpot", "p95"),
                    ("workload_completion", "value"),
                )
            )
        )
        print(f"database={run.artifacts.get('database', 'unavailable')}")
        await ctx.run.events.emit(
            EXPORTER_OUTPUT_COMPLETED,
            stage="exporter",
            data={"stream": "stdout"},
        )
        return run

    @staticmethod
    def _value(run: Run, name: str, statistic: str) -> str:
        point = run.metrics.get(name, {})
        value = point.get("statistics", {}).get(statistic)
        return "unavailable" if value is None else f"{float(value):.3f}"


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        name="console",
        stage="exporter",
        entrypoint=ConsoleExporter,
        version="1",
        description="Print a compact benchmark summary without creating files",
    ))


__all__ = ["ConsoleExporter", "register"]
