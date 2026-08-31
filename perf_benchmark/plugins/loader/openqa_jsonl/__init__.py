from __future__ import annotations

import asyncio
from pathlib import Path

from perf_benchmark.core.lifecycle import LOADER_BATCH_LOADED, LOADER_RECORD_INVALID
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import duckdb_connection, streaming_settings


class OpenQADatasetSource:
    def __init__(self, path: Path, ctx: StageContext) -> None:
        self.path = path
        self.ctx = ctx
        self.connection = duckdb_connection(ctx.run.config)
        self.closed = False

    async def batches(self):
        rows, _, _ = streaming_settings(self.ctx.run.config)
        try:
            reader = self.connection.execute(
                "SELECT row_number() OVER () - 1 AS source_order, * "
                "FROM read_json_auto(?, format='newline_delimited')",
                [str(self.path)],
            ).to_arrow_reader(rows)
            for index, batch in enumerate(reader):
                await self.ctx.run.events.emit(
                    LOADER_BATCH_LOADED, stage="loader",
                    data={"batch_index": index, "rows": batch.num_rows, "bytes": batch.nbytes},
                )
                yield batch
                await asyncio.sleep(0)
        except Exception as exc:
            await self.ctx.run.events.emit(
                LOADER_RECORD_INVALID, stage="loader",
                data={"source": str(self.path), "error": f"{type(exc).__name__}: {exc}"},
            )
            raise

    async def close(self) -> None:
        if not self.closed:
            self.connection.close()
            self.closed = True


class OpenQAJsonLinesLoader:
    async def open(self, run: Run, ctx: StageContext) -> OpenQADatasetSource:
        del run
        source = ctx.settings.get("source")
        if not source:
            raise ValueError("source is required")
        path = Path(str(source)).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        if not path.is_file():
            raise ValueError(f"OpenQA JSONL does not exist: {path}")
        with path.open("rb") as stream:
            if not stream.readable():
                raise ValueError(f"OpenQA JSONL is not readable: {path}")
        return OpenQADatasetSource(path, ctx)


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openqa-jsonl", "loader", OpenQAJsonLinesLoader, "2",
        "Stream OpenQA JSONL through DuckDB and Arrow",
    ))


__all__ = ["OpenQADatasetSource", "OpenQAJsonLinesLoader", "register"]
