from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass

from perf_benchmark.application.run.async_runtime import run_blocking
from perf_benchmark.application.execution.tuner import TrialObservation
from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjectionRef,
    ResultProjector,
)

_LOG = logging.getLogger(__name__)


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
        _LOG.info(
            "result_projection_begin run_id=%s trial_id=%s scope=%s formula=%s",
            intent.facts.run_id,
            intent.trial_id,
            intent.contract.scope,
            intent.contract.formula_identity,
        )
        try:
            projection = await run_blocking(
                self.projector.project,
                intent.facts,
                intent.contract,
                trial_id=intent.trial_id,
            )
            return projection
        except BaseException as error:
            _LOG.error(
                "result_projection_failed run_id=%s trial_id=%s error_type=%s",
                intent.facts.run_id,
                intent.trial_id,
                type(error).__name__,
                exc_info=True,
            )
            raise ResultProcessingFailed(
                f"result processing failed for run {intent.facts.run_id!r}; "
                f"diagnostics={self.projector.executions}: {error}"
            ) from error

    async def trial_observation(self, projection: ResultProjectionRef) -> TrialObservation:
        return await run_blocking(_trial_observation, projection)


def _trial_observation(projection: ResultProjectionRef) -> TrialObservation:
    with sqlite3.connect(projection.location) as connection:
        row = connection.execute(
            "SELECT projection_policy_json FROM trials WHERE trial_id=?",
            (projection.scope_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Result Projection contains no Trial {projection.scope_id!r}")
        policy = json.loads(row[0])
        if not isinstance(policy, dict):
            raise ValueError("Trial projection policy must be an object")
        points, values = _projection_observation_parts(projection)
        slo = _required_decision(points, "slo_passed")
        stop = _required_decision(points, "stop_passed")
        qualified = _required_decision(points, "trial_qualified")
        hard_failure = next(
            (
                metric.removeprefix("hard_failure_")
                for metric, statistic in points
                if statistic == "value" and metric.startswith("hard_failure_")
            ),
            None,
        )
        return TrialObservation(
            slo,
            stop,
            values,
            qualified,
            hard_failure,
        )


def _projection_observation_parts(
    projection: ResultProjectionRef,
) -> tuple[dict[tuple[str, str], float], dict[str, float]]:
    points: dict[tuple[str, str], float] = {}
    values: dict[str, float] = {}
    with sqlite3.connect(projection.location) as connection:
        for metric, statistic, value in connection.execute(
            "SELECT metric, statistic, value FROM projected_metric_points "
            "WHERE scope='trial' AND scope_id='' AND window='overall' AND value IS NOT NULL"
        ):
            points[(str(metric), str(statistic))] = float(value)
            if statistic != "value":
                values[f"{metric}.{statistic}"] = float(value)
    return points, values


def _required_decision(points: dict[tuple[str, str], float], metric: str) -> bool:
    try:
        return bool(points[(metric, "value")])
    except KeyError as error:
        raise ValueError(f"Result Projection is missing authoritative fact {metric!r}") from error




__all__ = ["ResultProcessingFailed", "ResultProcessingIntent", "ResultProcessor"]
