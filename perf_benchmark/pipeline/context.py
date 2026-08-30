from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns
from types import MappingProxyType
from typing import Any

from perf_benchmark.core.models import Trial
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.pipeline.measurement import MeasurementFact
from perf_benchmark.runtime.cancellation import CancellationToken


@dataclass(frozen=True, slots=True)
class StageContext:
    run: RunContext
    stage: str
    plugin: str
    settings: dict[str, Any]

    @property
    def base_dir(self) -> Path:
        return self.run.base_dir


@dataclass(slots=True)
class RunContext:
    run_id: str
    run_name: str
    config: dict[str, Any]
    base_dir: Path
    events: EventDispatcher
    cancellation: CancellationToken
    trial: Trial
    measurements: object | None = None

    def stage(self, name: str) -> StageContext:
        binding = self.config["pipeline"][name]
        return StageContext(self, name, str(binding["plugin"]), dict(binding.get("settings", {})))

    async def record(
        self, kind: str, *, at_ns: int | None = None,
        session_id: str | None = None, turn_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        if self.measurements is None:
            return
        await self.measurements.record(MeasurementFact(
            kind=kind, at_ns=at_ns if at_ns is not None else perf_counter_ns(),
            run_id=self.run_id, trial_id=self.trial.id, session_id=session_id,
            turn_id=turn_id, data=MappingProxyType(dict(data or {})),
        ))


__all__ = ["RunContext", "StageContext"]
