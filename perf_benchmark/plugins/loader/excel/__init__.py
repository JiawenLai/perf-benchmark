from __future__ import annotations

from collections.abc import Iterator
from importlib.metadata import version
from pathlib import Path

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
from perf_benchmark.pipeline.streaming import batch_policy


class _ExcelBackend:
    def __init__(self, files: tuple[Path, ...], sheet: str, reader_rows: int) -> None:
        self.files = iter(files)
        self.sheet = sheet
        self.reader_rows = reader_rows
        self.workbook = None
        self.rows: Iterator[tuple[object, ...]] | None = None
        self.headers: tuple[str, ...] | None = None
        self.first: pa.Table | None = None

    def open(self) -> pa.Schema:
        first = self._read_table()
        if first is None:
            raise ValueError("Excel dataset has no data rows")
        self.first = first
        return first.schema

    def next_batch(self) -> pa.Table | None:
        if self.first is not None:
            value = self.first
            self.first = None
            return value
        return self._read_table()

    def close(self) -> None:
        if self.workbook is not None:
            self.workbook.close()
            self.workbook = None

    def _open_file(self) -> bool:
        self.close()
        try:
            path = next(self.files)
        except StopIteration:
            return False
        from openpyxl import load_workbook

        self.workbook = load_workbook(path, read_only=True, data_only=True)
        if self.sheet not in self.workbook.sheetnames:
            raise ValueError("configured Excel sheet does not exist")
        self.rows = iter(self.workbook[self.sheet].iter_rows(values_only=True))
        try:
            raw_headers = next(self.rows)
        except StopIteration as exc:
            raise ValueError("Excel sheet is empty") from exc
        headers = tuple(str(value).strip() if value is not None else "" for value in raw_headers)
        if not headers or any(not value for value in headers):
            raise ValueError("Excel headers must be non-empty")
        if len(set(headers)) != len(headers):
            raise ValueError("Excel headers must be unique")
        if self.headers is None:
            self.headers = headers
        elif headers != self.headers:
            raise TypeError("Excel files do not have identical headers")
        return True

    def _read_table(self) -> pa.Table | None:
        values: list[dict[str, object]] = []
        while len(values) < self.reader_rows:
            if self.rows is None and not self._open_file():
                break
            assert self.rows is not None and self.headers is not None
            try:
                row = next(self.rows)
            except StopIteration:
                self.rows = None
                continue
            if len(row) > len(self.headers):
                raise ValueError("Excel row has more cells than the header")
            padded = tuple(row) + (None,) * (len(self.headers) - len(row))
            values.append(dict(zip(self.headers, padded)))
        return pa.Table.from_pylist(values) if values else None


class _ExcelPlan:
    def __init__(self, files: tuple[Path, ...], sheet: str, reader_rows: int) -> None:
        self.files = files
        self.sheet = sheet
        self.reader_rows = reader_rows

    def infer_schema(self) -> pa.Schema:
        backend = _ExcelBackend(self.files, self.sheet, self.reader_rows)
        try:
            return backend.open()
        finally:
            backend.close()

    def open_shard(
        self,
        files: tuple[Path, ...],
        schema: pa.Schema,
        memory_bytes: int,
    ) -> SyncBatchBackend:
        del schema, memory_bytes
        return _ExcelBackend(files, self.sheet, self.reader_rows)


class ExcelLoader:
    async def open(self, run: Run, ctx: StageContext) -> DatasetSource:
        del run
        sheet = ctx.settings.get("sheet")
        if not isinstance(sheet, str) or not sheet:
            raise ValueError("excel sheet is required")
        source_value = ctx.settings.get("source")
        if not isinstance(source_value, (str, list, tuple)):
            raise ValueError("excel source is required")
        files = resolve_local_files(
            source_value, base_dir=ctx.base_dir, suffixes=frozenset({".xlsx"})
        )
        policy = batch_policy(ctx.run.config)
        plan = _ExcelPlan(files, sheet, policy.reader_batch_rows)
        return await LocalDatasetSource.open(
            LocalDatasetPlan(
                source_kind="excel",
                files=files,
                identity={"sheet": sheet},
                library_version=version("openpyxl"),
                infer_schema=plan.infer_schema,
                open_shard=plan.open_shard,
            ),
            ctx,
        )


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "excel", "loader", ExcelLoader,
        "Stream XLSX worksheet rows through OpenPyXL read-only mode",
    ))


__all__ = ["ExcelLoader", "register"]
