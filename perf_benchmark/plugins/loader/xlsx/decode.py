"""xlsx physical decode owned by the xlsx Loader Plugin."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders.support import (
    LoaderError,
    _InputBatchBuilder,
    _profile_limits,
)
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch


def read_xlsx_file(path: Path) -> Iterator[tuple[str, Mapping[str, object]]]:
    try:
        import openpyxl
    except ImportError as error:
        raise LoaderError("XLSX loading requires openpyxl") from error
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        try:
            headers = tuple(
                str(value) if value is not None else "" for value in next(rows)
            )
        except StopIteration as error:
            raise LoaderError(f"XLSX file has no header row: {path}") from error
        if not headers or any(not value for value in headers):
            raise LoaderError(f"XLSX header must be non-empty: {path}")
        for row_number, values in enumerate(rows, start=2):
            yield f"{path}:row-{row_number}", dict(zip(headers, values))
    finally:
        workbook.close()


def load_xlsx_batches(files, plan, ordered_file_rows) -> Iterator[ProfileInputBatch]:
    """Decode XLSX files into ProfileInputBatch values."""

    source_order = 0
    builder = _InputBatchBuilder(_profile_limits(plan))
    for source_ref, value in ordered_file_rows(files, plan, read_xlsx_file):
        yield from builder.add(source_ref, source_order, value)
        source_order += 1
    yield from builder.finish()


__all__ = ["load_xlsx_batches", "read_xlsx_file"]
