from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from perf_benchmark.core.lifecycle import LifecycleEvent


@dataclass(frozen=True, slots=True)
class HookContext:
    run_id: str
    run_name: str
    base_dir: Path
    stage: str | None = None

    def for_stage(self, stage: str | None) -> HookContext:
        return HookContext(self.run_id, self.run_name, self.base_dir, stage)


class LifecycleHook(Protocol):
    async def handle(
        self,
        event: LifecycleEvent,
        payload: object,
        ctx: HookContext,
    ) -> object | None: ...


__all__ = ["HookContext", "LifecycleHook"]
