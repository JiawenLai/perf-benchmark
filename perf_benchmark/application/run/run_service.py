from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.application.run.benchmark import ApplicationResult, run_benchmark
from perf_benchmark.application.run.worker import RunWorkerSupervisor
from perf_benchmark.config.benchmark_definition import BenchmarkCompilation

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class HeadlessRunRequest:
    config: BenchmarkCompilation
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
        _LOG.info(
            "web_run_worker_begin run_id=%s command_size=%d environment_keys=%d",
            request.run_id,
            len(request.command),
            len(request.environment),
        )
        await self._supervisor.start(request.run_id, request.command, env=request.environment)
        try:
            await asyncio.sleep(0)
            returncode = await self._supervisor.wait(request.run_id)
        except asyncio.CancelledError:
            await self._supervisor.cancel(request.run_id)
            raise
        value = _read_status(request.status_path)
        if returncode != 0:
            _LOG.error(
                "web_run_worker_failed run_id=%s returncode=%s",
                request.run_id,
                returncode,
            )
            raise RuntimeError(str(value.get("error") or f"worker exited with {returncode}"))
        _LOG.info("web_run_worker_complete run_id=%s returncode=%s", request.run_id, returncode)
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
        runner: Callable[[BenchmarkCompilation], Awaitable[ApplicationResult]] = run_benchmark,
    ) -> None:
        self._runner = runner

    async def execute(self, request: HeadlessRunRequest) -> ApplicationResult:
        _LOG.info("headless_run_begin requested_run_id=%s", request.run_id)
        result = await self._runner(request.config, run_id=request.run_id)
        _LOG.info(
            "headless_run_complete run_id=%s trials=%d",
            getattr(result, "run_id", request.run_id),
            len(getattr(result, "trials", ())),
        )
        return result
