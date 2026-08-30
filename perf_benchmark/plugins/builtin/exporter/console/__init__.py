from __future__ import annotations

from perf_benchmark.core.lifecycle import EXPORTER_OUTPUT_COMPLETED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry


class ConsoleExporter:
    async def export(self, run: Run, results, ctx: StageContext) -> None:
        print(
            f"run={run.id} status={run.status} trials={results.count('trial', run.id)} "
            f"sessions={results.count('session', run.id)} turns={results.count('turn', run.id)}"
        )
        print("metrics " + " ".join(
            f"{name}={self._value(run, name, statistic)}"
            for name, statistic in (
                ("workload_rps", "value"), ("ttft", "p50"), ("ttft", "p95"),
                ("tpot", "p50"), ("tpot", "p95"), ("workload_completion", "value"),
            )
        ))
        print(f"database={run.artifacts.get('database', 'unavailable')}")
        await ctx.run.events.emit(
            EXPORTER_OUTPUT_COMPLETED, stage="exporter", data={"stream": "stdout"}
        )

    @staticmethod
    def _value(run: Run, name: str, statistic: str) -> str:
        value = run.metrics.get(name, {}).get("statistics", {}).get(statistic)
        return "unavailable" if value is None else f"{float(value):.3f}"


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "console", "exporter", ConsoleExporter, "2",
        "Print a ResultReader-backed benchmark summary",
    ))


__all__ = ["ConsoleExporter", "register"]
