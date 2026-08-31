from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns
from types import MappingProxyType
from typing import Any, Protocol

from perf_benchmark.core.models import Run, Trial
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.pipeline.measurement import MeasurementFact
from perf_benchmark.pipeline.payloads import PayloadStore
from perf_benchmark.runtime.cancellation import CancellationToken


class MeasurementRecorder(Protocol):
    async def record(self, fact: MeasurementFact) -> None: ...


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
    payloads: PayloadStore
    trial: Trial | None = None
    measurements: MeasurementRecorder | None = None

    def stage(self, name: str) -> StageContext:
        binding = self.config["pipeline"][name]
        return StageContext(self, name, str(binding["plugin"]), dict(binding.get("settings", {})))

    async def record(
        self, kind: str, *, at_ns: int | None = None,
        trial_id: str | None = None,
        session_id: str | None = None, turn_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        if self.measurements is None:
            return
        await self.measurements.record(MeasurementFact(
            kind=kind, at_ns=at_ns if at_ns is not None else perf_counter_ns(),
            run_id=self.run_id,
            trial_id=trial_id or (self.trial.id if self.trial is not None else None),
            session_id=session_id,
            turn_id=turn_id, data=MappingProxyType(dict(data or {})),
        ))

    def for_trial(self, domain_run: Run, trial: Trial) -> TrialContext:
        return TrialContext(domain_run, trial, self)


@dataclass(frozen=True, slots=True)
class TrialContext:
    domain_run: Run
    trial: Trial
    run: RunContext

    @property
    def events(self) -> EventDispatcher:
        return self.run.events

    @property
    def cancellation(self) -> CancellationToken:
        return self.run.cancellation

    @property
    def payloads(self) -> PayloadStore:
        return self.run.payloads

    async def record(
        self, kind: str, *, at_ns: int | None = None,
        session_id: str | None = None, turn_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        await self.run.record(
            kind,
            at_ns=at_ns,
            trial_id=self.trial.id,
            session_id=session_id,
            turn_id=turn_id,
            data=data,
        )


__all__ = ["RunContext", "StageContext", "TrialContext"]
