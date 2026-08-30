from __future__ import annotations

from perf_benchmark.core.lifecycle import EXPORTER_OUTPUT_COMPLETED
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry


class ConsoleExporter:
    async def export(
        self,
        run_id: str,
        results,
        ctx: StageContext,
    ) -> None:
        summary = results.summary(run_id)
        metrics = results.metric_points(
            run_id,
            names=(
                "workload_rps",
                "ttft",
                "tpot",
                "workload_completion",
            ),
        )
        print(
            f"run={run_id} status={summary['status']} "
            f"trials={summary['trial_count']} "
            f"sessions={summary['session_count']} "
            f"turns={summary['turn_count']}"
        )
        print("metrics " + " ".join(
            f"{name}={self._value(metrics, name, statistic)}"
            for name, statistic in (
                ("workload_rps", "value"),
                ("ttft", "p50"),
                ("ttft", "p95"),
                ("tpot", "p50"),
                ("tpot", "p95"),
                ("workload_completion", "value"),
            )
        ))
        print(f"database={results.location}")
        await ctx.run.events.emit(
            EXPORTER_OUTPUT_COMPLETED,
            stage="exporter",
            data={"stream": "stdout"},
        )

    @staticmethod
    def _value(metrics, name: str, statistic: str) -> str:
        value = (
            metrics.get(name, {})
            .get("statistics", {})
            .get(statistic)
        )
        return (
            "unavailable"
            if value is None
            else f"{float(value):.3f}"
        )


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "console",
        "exporter",
        ConsoleExporter,
        "3",
        "Print a ResultReader-only benchmark summary",
    ))


__all__ = ["ConsoleExporter", "register"]
