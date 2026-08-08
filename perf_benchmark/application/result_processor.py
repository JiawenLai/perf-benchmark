"""Async application boundary for formal projection and identified post-processing."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.application.tuner import TrialObservation
from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjectionRef,
    ResultProjector,
)


@dataclass(frozen=True, slots=True)
class ResultProcessingIntent:
    facts: PersistedRunFactsRef
    contract: ProjectionContract
    trial_id: str | None = None


class ResultProcessingFailed(RuntimeError):
    pass


class ResultProcessor:
    def __init__(self, projector: ResultProjector) -> None:
        self.projector = projector

    async def process(self, intent: ResultProcessingIntent) -> ResultProjectionRef:
        if not isinstance(intent.facts, PersistedRunFactsRef):
            raise TypeError("ResultProcessor consumes only Persisted Run Facts")
        try:
            return await run_blocking(
                self.projector.project,
                intent.facts,
                intent.contract,
                trial_id=intent.trial_id,
            )
        except BaseException as error:
            raise ResultProcessingFailed(
                f"result processing failed for run {intent.facts.run_id!r}; "
                f"diagnostics={self.projector.executions}: {error}"
            ) from error

    async def trial_observation(self, projection: ResultProjectionRef) -> TrialObservation:
        return await run_blocking(_trial_observation, projection)


def _trial_observation(projection: ResultProjectionRef) -> TrialObservation:
    points, values = _projection_observation_parts(projection)
    return TrialObservation(
        bool(points.get(("capacity", "passed"), 1.0)),
        bool(points.get(("sweep_guard", "passed"), 1.0)),
        values,
        bool(points.get(("capacity_qualified", "value"), 1.0))
        and bool(points.get(("sweep_qualified", "value"), 1.0)),
    )


def _projection_observation_parts(
    projection: ResultProjectionRef,
) -> tuple[dict[tuple[str, str], float], dict[str, float]]:
    points: dict[tuple[str, str], float] = {}
    values: dict[str, float] = {}
    with sqlite3.connect(projection.location) as connection:
        for metric, statistic, value in connection.execute(
            "SELECT metric, statistic, value FROM projected_metric_points WHERE value IS NOT NULL"
        ):
            points[(str(metric), str(statistic))] = float(value)
            if {"value": True, "mean": True}.get(statistic, False):
                values[str(metric)] = float(value)
                values[f"{metric}_{statistic}"] = float(value)
    return points, values


__all__ = ["ResultProcessingFailed", "ResultProcessingIntent", "ResultProcessor"]
