"""Inspect gateway mirror samples concurrently with the Run, outside request timing."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import json
import sys

from perf_benchmark.pipeline.context import ExporterContext
from perf_benchmark.pipeline.contracts.exporter import ExportResult
from perf_benchmark.pipeline.contracts.results import ResultReader
from perf_benchmark.plugins import register_plugin

from .settings import InspectorSettings, parse_settings, resolve_api_key


class InspectionProcess:
    def __init__(self, process: asyncio.subprocess.Process):
        self.process = process
        self._closing: asyncio.Task | None = None

    def check_health(self) -> None:
        if self.process.returncode is not None and self._closing is None:
            raise RuntimeError(f"response-inspector worker exited with status {self.process.returncode}")

    async def close(self) -> None:
        if self._closing is None:
            exited = self.process.returncode
            self._closing = asyncio.create_task(self._stop(exited))
        try:
            await asyncio.shield(self._closing)
        except asyncio.CancelledError:
            await self._closing
            raise

    async def _stop(self, exited: int | None) -> None:
        if self.process.stdin is not None:
            self.process.stdin.close()
        forced_stop = False
        try:
            await asyncio.wait_for(self.process.wait(), 2)
        except TimeoutError:
            try:
                self.process.kill()
                forced_stop = True
            except ProcessLookupError:
                pass
            await self.process.wait()
        if exited is not None or (self.process.returncode != 0 and not forced_stop):
            raise RuntimeError(f"response-inspector worker exited with status {self.process.returncode}")


@register_plugin(
    stage="exporter", name="response-inspector",
    description="Inspect saved visible responses with an independent JSON judge",
    settings_parser=parse_settings,
)
class ResponseInspector:
    def __init__(self, settings: object):
        if not isinstance(settings, InspectorSettings):
            raise TypeError("response-inspector exporter requires parsed settings")
        self.settings = settings

    @property
    def drain_timeout_seconds(self) -> float:
        return self.settings.drain_timeout_seconds

    def inspection_config(self) -> dict:
        return self.settings.inspection_config()

    async def start_inspection(self, endpoint: str) -> InspectionProcess:
        settings = asdict(self.settings)
        settings["apikey"] = resolve_api_key(self.settings)
        config = json.dumps({"settings": settings, "endpoint": endpoint}).encode() + b"\n"
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", __name__ + ".worker",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        handle = InspectionProcess(proc)
        try:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(config)
            await proc.stdin.drain()
            ready = await asyncio.wait_for(proc.stdout.readline(), timeout=20)
            if ready != b"ready\n":
                raise RuntimeError("response-inspector worker failed to start")
        except BaseException:
            await handle.close()
            raise
        return handle

    async def export(self, run_id: str, results: ResultReader, ctx: ExporterContext) -> ExportResult:
        # Structured verdicts already belong to the Saver. Offline export has no judge side effects.
        return ExportResult()


__all__ = ["ResponseInspector", "InspectorSettings", "parse_settings"]
