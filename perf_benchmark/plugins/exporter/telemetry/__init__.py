"""Mount overall trial metrics from ResultReader as a JSON telemetry snapshot."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from perf_benchmark.pipeline.context import ExporterContext
from perf_benchmark.pipeline.contracts.exporter import ExportOutput, ExportResult
from perf_benchmark.pipeline.contracts.results import ResultReader
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.exporter.telemetry.export import write_export


@dataclass(frozen=True, slots=True)
class TelemetrySettings:
    output: str


def parse_settings(settings: dict[str, Any]) -> TelemetrySettings:
    unknown = sorted(set(settings) - {"output"})
    if unknown:
        raise ValueError(
            "unknown telemetry exporter settings: " + ", ".join(unknown)
        )
    output = settings.get("output", "telemetry.json")
    if not isinstance(output, str) or not output.strip():
        raise ValueError("telemetry.output must be a nonempty path")
    return TelemetrySettings(output)


@register_plugin(
    stage="exporter",
    name="telemetry",
    description="Mount overall trial metrics as a JSON telemetry snapshot",
    settings_parser=parse_settings,
)
class TelemetryExporter:
    def __init__(self, settings: object) -> None:
        if not isinstance(settings, TelemetrySettings):
            raise TypeError("telemetry exporter requires parsed settings")
        self.settings = settings

    async def export(
        self,
        run_id: str,
        results: ResultReader,
        ctx: ExporterContext,
    ) -> ExportResult:
        path = (ctx.base_dir / Path(self.settings.output).expanduser()).resolve()
        database = str(Path(results.location).resolve())
        if str(path) in {database, database + "-wal", database + "-shm"}:
            raise ValueError("telemetry output must not replace the result database")
        await asyncio.to_thread(write_export, run_id, results, path)
        return ExportResult(
            (ExportOutput(kind="telemetry", location=str(path), format="json"),)
        )


__all__ = ["TelemetryExporter", "TelemetrySettings", "parse_settings"]
