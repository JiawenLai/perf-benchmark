from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.runtime.cancellation import CancellationToken


@dataclass(frozen=True, slots=True)
class StageContext:
    run: RunContext
    stage: str
    plugin: str
    settings: dict[str, Any]

    @property
    def run_name(self) -> str:
        return self.run.run_name

    @property
    def base_dir(self) -> Path:
        return self.run.base_dir


@dataclass(slots=True)
class RunContext:
    run_name: str
    config: dict[str, Any]
    base_dir: Path
    events: EventDispatcher
    cancellation: CancellationToken
    executor_factory: object | None = None

    def stage(self, name: str) -> StageContext:
        binding = self.config["pipeline"][name]
        return StageContext(
            run=self,
            stage=name,
            plugin=str(binding["plugin"]),
            settings=dict(binding.get("settings", {})),
        )
