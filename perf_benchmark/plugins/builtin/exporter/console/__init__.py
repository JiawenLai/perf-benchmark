from __future__ import annotations

from collections import defaultdict
import logging

from perf_benchmark.core.lifecycle import EXPORTER_OUTPUT_COMPLETED
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.builtin.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.builtin.metrics.standard.distributions import (
    REPETITION_STATISTICS,
)
from perf_benchmark.plugins.builtin.metrics.standard.windows import WINDOW_ORDER

logger = logging.getLogger("perf_benchmark.exporter.console")


class ConsoleExporter:
    async def export(self, run_id: str, results, ctx: StageContext) -> None:
        summary = results.summary(run_id)
        logger.info(
            "stage=exporter event=exporter.run.summary "
            f"run={run_id} status={summary['status']} "
            f"trials={summary['trial_count']} "
            f"sessions={summary['session_count']} "
            f"turns={summary['turn_count']}"
        )
        for trial in results.trials(run_id):
            trial_id = str(trial["trial_id"])
            for window in WINDOW_ORDER:
                metrics = results.metric_points(
                    run_id,
                    scope="trial",
                    scope_id=trial_id,
                    window=window,
                )
                for name, definition in METRIC_CATALOG.items():
                    point = metrics.get(name, {})
                    statistics = point.get("statistics", {})
                    fields = [
                        f"trial={trial['name']}",
                        f"concurrency={trial['parameters'].get('concurrency', 'unknown')}",
                        f"window={window}",
                        f"metric={name}",
                        f"unit={definition.unit}",
                        f"availability={point.get('availability', 'unavailable')}",
                    ]
                    reason = point.get("unavailable_reason", "metric_point_missing")
                    if point.get("availability") != "available" and reason:
                        fields.append(f"reason={reason}")
                    fields.extend(
                        f"{statistic}={self._format(statistics.get(statistic))}"
                        for statistic in definition.statistics
                    )
                    logger.info(
                        "stage=exporter event=exporter.trial.metric %s",
                        " ".join(fields),
                    )
        for sweep in results.sweep_points(run_id):
            point_id = str(sweep["sweep_point_id"])
            for window in WINDOW_ORDER:
                metrics = results.metric_points(
                    run_id,
                    scope="sweep-point",
                    scope_id=point_id,
                    window=window,
                )
                for metric, point in metrics.items():
                    grouped: dict[str, dict[str, object]] = defaultdict(dict)
                    for statistic, value in point["statistics"].items():
                        original, summary_name = _split_repetition(statistic)
                        grouped[original][summary_name] = value
                    for original, statistics in sorted(grouped.items()):
                        fields = [
                            f"sweep_point={point_id}",
                            f"concurrency={sweep['concurrency']}",
                            f"window={window}",
                            f"metric={metric}",
                            f"statistic={original}",
                            f"unit={point.get('unit', '')}",
                            f"availability={point.get('availability', 'unavailable')}",
                        ]
                        fields.extend(
                            f"{name}={self._format(statistics.get(name))}"
                            for name in REPETITION_STATISTICS
                            if name in statistics
                        )
                        if "" in statistics:
                            fields.append(
                                f"value={self._format(statistics[''])}"
                            )
                        logger.info(
                            "stage=exporter event=exporter.sweep.metric %s",
                            " ".join(fields),
                        )
        logger.info(
            "stage=exporter event=exporter.artifact database=%s",
            results.location,
        )
        await ctx.run.events.emit(
            EXPORTER_OUTPUT_COMPLETED,
            stage="exporter",
            data={"stream": "stdout"},
        )

    @staticmethod
    def _format(value) -> str:
        if value is None:
            return "none"
        if isinstance(value, bool):
            return str(value).lower()
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            return f"{value:.3f}"
        return str(value)


def _split_repetition(statistic: str) -> tuple[str, str]:
    for suffix in sorted(REPETITION_STATISTICS, key=len, reverse=True):
        marker = f"_{suffix}"
        if statistic.endswith(marker):
            return statistic[:-len(marker)], suffix
    return statistic, ""


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "console",
        "exporter",
        ConsoleExporter,
        "6",
        "Log complete Trial-window and sweep-point metric matrices",
    ))


__all__ = ["ConsoleExporter", "register"]
