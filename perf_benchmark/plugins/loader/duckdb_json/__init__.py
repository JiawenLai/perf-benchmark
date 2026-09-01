from __future__ import annotations

from pathlib import Path
import duckdb
import pyarrow as pa

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import DatasetSource
from perf_benchmark.pipeline.datasets import (
    LocalDatasetPlan,
    LocalDatasetSource,
    SyncBatchBackend,
    resolve_local_files,
)
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import batch_policy, duckdb_connection


class _DuckDBJSONBackend:
    def __init__(
        self,
        files: tuple[Path, ...],
        mode: str,
        config: dict,
        columns: str | None = None,
    ) -> None:
        self.files = files
        self.mode = mode
        self.config = config
        self.columns = columns
        self.connection: duckdb.DuckDBPyConnection | None = None
        self.reader: pa.RecordBatchReader | None = None

    def open(self) -> pa.Schema:
        self.connection = duckdb_connection(self.config)
        paths = ", ".join(
            "'" + str(path).replace("'", "''") + "'" for path in self.files
        )
        columns = f", columns={self.columns}" if self.columns is not None else ""
        query = (
            f"SELECT * FROM read_json([{paths}], "
            f"format='{self.mode}'{columns})"
        )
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


class _DuckDBJSONPlan:
    def __init__(self, files: tuple[Path, ...], mode: str, config: dict) -> None:
        self.files = files
        self.mode = mode
        self.config = config
        self.columns: str | None = None

    def infer_schema(self) -> pa.Schema:
        connection = duckdb_connection(self.config)
        try:
            paths = _paths_sql(self.files)
            rows = connection.execute(
                f"DESCRIBE SELECT * FROM read_json([{paths}], format='{self.mode}')"
            ).fetchall()
            self.columns = "{" + ", ".join(
                "'" + str(name).replace("'", "''") + "': '"
                + str(kind).replace("'", "''") + "'"
                for name, kind, *_ in rows
            ) + "}"
            reader = connection.execute(
                f"SELECT * FROM read_json([{paths}], format='{self.mode}', "
                f"columns={self.columns})"
            ).to_arrow_reader(batch_size=1)
            try:
                return reader.schema
            finally:
                reader.close()
        finally:
            connection.close()

    def open_shard(
        self,
        files: tuple[Path, ...],
        schema: pa.Schema,
        memory_bytes: int,
    ) -> SyncBatchBackend:
        del schema
        if self.columns is None:
            raise RuntimeError("DuckDB JSON schema was not inferred")
        config = dict(self.config)
        streaming = dict(config.get("streaming", {}))
        streaming["memory_limit"] = f"{max(1, memory_bytes // 1_000_000)}MB"
        config["streaming"] = streaming
        return _DuckDBJSONBackend(files, self.mode, config, self.columns)


class DuckDBJSONLoader:
    async def open(self, run: Run, ctx: StageContext) -> DatasetSource:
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
        plan = _DuckDBJSONPlan(files, mode, ctx.run.config)
        return await LocalDatasetSource.open(
            LocalDatasetPlan(
                source_kind="duckdb-json",
                files=files,
                identity={"format": mode},
                library_version=duckdb.__version__,
                infer_schema=plan.infer_schema,
                open_shard=plan.open_shard,
            ),
            ctx,
        )


def _paths_sql(files: tuple[Path, ...]) -> str:
    return ", ".join(
        "'" + str(path).replace("'", "''") + "'" for path in files
    )


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "duckdb-json", "loader", DuckDBJSONLoader,
        "Stream top-level JSON record collections through DuckDB",
    ))


__all__ = ["DuckDBJSONLoader", "register"]
