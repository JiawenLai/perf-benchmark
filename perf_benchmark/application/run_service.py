from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.application.benchmark import ApplicationResult, run_benchmark
from perf_benchmark.application.worker import RunWorkerSupervisor
from perf_benchmark.config import EffectiveConfig


@dataclass(frozen=True, slots=True)
class HeadlessRunRequest:
    config: EffectiveConfig
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class WebRunRequest:
    run_id: str
    command: tuple[str, ...]
    environment: Mapping[str, str]
    status_path: Path


class WebRunService:
    def __init__(self, supervisor: RunWorkerSupervisor) -> None:
        self._supervisor = supervisor

    async def execute(self, request: WebRunRequest) -> dict[str, object]:
        await self._supervisor.start(request.run_id, request.command, env=request.environment)
        try:
            await asyncio.sleep(0)
            returncode = await self._supervisor.wait(request.run_id)
        except asyncio.CancelledError:
            await self._supervisor.cancel(request.run_id)
            raise
        value = _read_status(request.status_path)
        if returncode != 0:
            raise RuntimeError(str(value.get("error") or f"worker exited with {returncode}"))
        return value


def _read_status(status_path: Path) -> dict[str, object]:
    if not status_path.is_file():
        return {}
    try:
        parsed = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


class HeadlessRunService:
    """One-shot Run entrypoint shared by headless and future Web workers."""

    def __init__(
        self,
        runner: Callable[[EffectiveConfig], Awaitable[ApplicationResult]] = run_benchmark,
    ) -> None:
        self._runner = runner

    async def execute(self, request: HeadlessRunRequest) -> ApplicationResult:
        return await self._runner(request.config, run_id=request.run_id)
