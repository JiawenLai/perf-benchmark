from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.pipeline.measurement import ResponseTrace
from perf_benchmark.pipeline.payloads import BlobStore
from perf_benchmark.runtime.cancellation import CancellationToken


class MeasurementRecorder(Protocol):
    def attach_response(self, trace: ResponseTrace) -> None: ...
    def record_turn(self, turn: Turn) -> None: ...
    def record_session(self, session: Session) -> None: ...
    def record_occupancy(self, kind: str, at_ns: int, value: int) -> None: ...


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
    payloads: BlobStore
    trial: Trial | None = None
    measurements: MeasurementRecorder | None = None

    def stage(self, name: str) -> StageContext:
        binding = self.config["pipeline"][name]
        return StageContext(self, name, str(binding["plugin"]), dict(binding.get("settings", {})))

    def attach_response(self, trace: ResponseTrace) -> None:
        if self.measurements is not None:
            self.measurements.attach_response(trace)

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
    def payloads(self) -> BlobStore:
        return self.run.payloads

    def attach_response(self, trace: ResponseTrace) -> None:
        self.run.attach_response(trace)


__all__ = ["RunContext", "StageContext", "TrialContext"]
