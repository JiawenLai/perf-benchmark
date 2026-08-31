from __future__ import annotations

from pathlib import Path

import duckdb
import pyarrow as pa

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.datasets import ThreadedDatasetSource, resolve_local_files
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import batch_policy, duckdb_connection


class _DuckDBJSONBackend:
    def __init__(self, files: tuple[Path, ...], mode: str, config: dict) -> None:
        self.files = files
        self.mode = mode
        self.config = config
        self.connection: duckdb.DuckDBPyConnection | None = None
        self.reader: pa.RecordBatchReader | None = None

    def open(self) -> pa.Schema:
        self.connection = duckdb_connection(self.config)
        paths = ", ".join(
            "'" + str(path).replace("'", "''") + "'" for path in self.files
        )
        query = f"SELECT * FROM read_json([{paths}], format='{self.mode}')"
        self.reader = self.connection.execute(query).to_arrow_reader(
            batch_size=batch_policy(self.config).reader_batch_rows
        )
        return self.reader.schema

    def next_batch(self) -> pa.RecordBatch | None:
        assert self.reader is not None
        try:
            return self.reader.read_next_batch()
        except StopIteration:
            return None

    def close(self) -> None:
        if self.reader is not None:
            self.reader.close()
            self.reader = None
        if self.connection is not None:
            self.connection.close()
            self.connection = None


class DuckDBJSONLoader:
    async def open(self, run: Run, ctx: StageContext) -> ThreadedDatasetSource:
        del run
        mode = ctx.settings.get("format")
        if mode not in {"array", "unstructured"}:
            raise ValueError("duckdb-json format must be array or unstructured")
        source_value = ctx.settings.get("source")
        if not isinstance(source_value, (str, list, tuple)):
            raise ValueError("duckdb-json source is required")
        files = resolve_local_files(
            source_value, base_dir=ctx.base_dir, suffixes=frozenset({".json"})
        )
        source = ThreadedDatasetSource(
            _DuckDBJSONBackend(files, mode, ctx.run.config),
            batch_policy(ctx.run.config),
            ctx,
            source_kind="duckdb-json",
        )
        try:
            await source.start()
        except BaseException:
            await source.close()
            raise
        return source


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "duckdb-json", "loader", DuckDBJSONLoader, "1",
        "Stream top-level JSON record collections through DuckDB",
    ))


__all__ = ["DuckDBJSONLoader", "register"]
