from __future__ import annotations

import asyncio
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import duckdb
import pyarrow as pa

from perf_benchmark.pipeline.streaming import duckdb_connection


class AsyncDuckDB:
    """Own one DuckDB connection and reader on one background thread."""

    def __init__(self, config: dict[str, Any], name: str) -> None:
        self.config = config
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self.connection: duckdb.DuckDBPyConnection | None = None
        self.reader: pa.RecordBatchReader | None = None

    async def open(self) -> None:
        await self._call(self._open)

    def _open(self) -> None:
        self.connection = duckdb_connection(self.config)

    async def execute(
        self,
        sql: str,
        parameters: Sequence[object] | None = None,
    ) -> None:
        await self._call(self._execute, sql, parameters or [])

    def _execute(self, sql: str, parameters: Sequence[object]) -> None:
        self._connection().execute(sql, parameters)

    async def insert(self, table: str, batch: pa.RecordBatch) -> None:
        await self._call(self._insert, table, batch)

    def _insert(self, table: str, batch: pa.RecordBatch) -> None:
        connection = self._connection()
        connection.register("_arrow_batch", batch)
        try:
            connection.execute(f"INSERT INTO {table} SELECT * FROM _arrow_batch")
        finally:
            connection.unregister("_arrow_batch")

    async def scalar(
        self,
        sql: str,
        parameters: Sequence[object] | None = None,
    ) -> Any:
        return await self._call(self._scalar, sql, parameters or [])

    def _scalar(self, sql: str, parameters: Sequence[object]) -> Any:
        row = self._connection().execute(sql, parameters).fetchone()
        if row is None:
            raise RuntimeError("DuckDB query returned no row")
        return row[0]

    async def query(
        self,
        sql: str,
        parameters: Sequence[object],
        batch_rows: int,
    ) -> None:
        await self._call(self._query, sql, parameters, batch_rows)

    def _query(
        self,
        sql: str,
        parameters: Sequence[object],
        batch_rows: int,
    ) -> None:
        self.reader = self._connection().execute(sql, parameters).to_arrow_reader(
            batch_size=batch_rows
        )

    async def next_batch(self) -> pa.RecordBatch | None:
        return await self._call(self._next_batch)

    def _next_batch(self) -> pa.RecordBatch | None:
        assert self.reader is not None
        try:
            return self.reader.read_next_batch()
        except StopIteration:
            return None

    async def close(self) -> None:
        try:
            await self._call(self._close)
        finally:
            self.executor.shutdown(wait=True, cancel_futures=True)

    def _close(self) -> None:
        if self.reader is not None:
            self.reader.close()
            self.reader = None
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def _connection(self) -> duckdb.DuckDBPyConnection:
        if self.connection is None:
            raise RuntimeError("DuckDB connection is not open")
        return self.connection

    async def _call(self, function, *args):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, lambda: function(*args))


__all__ = ["AsyncDuckDB"]
