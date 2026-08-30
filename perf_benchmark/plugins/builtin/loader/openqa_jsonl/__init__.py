from __future__ import annotations

import json
import logging
from pathlib import Path

from perf_benchmark.core.lifecycle import LOADER_RECORD_INVALID, LOADER_RECORD_LOADED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry

logger = logging.getLogger("perf_benchmark.loader.openqa_jsonl")


class OpenQAJsonLinesLoader:
    async def load(self, run: Run, ctx: StageContext) -> Run:
        source = ctx.settings.get("source")
        if not source:
            raise ValueError("source is required")
        path = Path(str(source)).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        records: list[dict] = []
        logger.info("OpenQA load started run_id=%s path=%s", run.id, path)
        with path.open("r", encoding=str(ctx.settings.get("encoding", "utf-8"))) as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise TypeError(f"{path}:{line_number}: record must be an object")
                except Exception as exc:
                    await ctx.run.events.emit(
                        LOADER_RECORD_INVALID,
                        stage="loader",
                        data={"line": line_number, "error": f"{type(exc).__name__}: {exc}"},
                    )
                    raise
                records.append(value)
                await ctx.run.events.emit(
                    LOADER_RECORD_LOADED,
                    stage="loader",
                    data={"line": line_number, "record_index": len(records) - 1},
                )
        run.raw_records = records
        run.measurements["loaded_records"] = len(records)
        logger.info("OpenQA load completed run_id=%s records=%d", run.id, len(records))
        return run


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        name="openqa-jsonl",
        stage="loader",
        entrypoint=OpenQAJsonLinesLoader,
        version="1",
        description="Load OpenQA JSONL records without interpreting their schema",
    ))


__all__ = ["OpenQAJsonLinesLoader", "register"]
