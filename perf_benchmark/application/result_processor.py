"""Async application boundary for formal projection and identified post-processing."""

from __future__ import annotations

from dataclasses import dataclass

from perf_benchmark.application.async_runtime import run_blocking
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


class ResultProcessor:
    def __init__(self, projector: ResultProjector) -> None:
        self.projector = projector

    async def process(self, intent: ResultProcessingIntent) -> ResultProjectionRef:
        if not isinstance(intent.facts, PersistedRunFactsRef):
            raise TypeError("ResultProcessor consumes only Persisted Run Facts")
        return await run_blocking(
            self.projector.project,
            intent.facts,
            intent.contract,
            trial_id=intent.trial_id,
        )


__all__ = ["ResultProcessingIntent", "ResultProcessor"]
