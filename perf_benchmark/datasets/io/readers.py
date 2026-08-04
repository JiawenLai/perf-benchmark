from __future__ import annotations

import csv
import gc
import json
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import Iterator

import ijson

from perf_benchmark.core.errors import DatasetPreparationError
from perf_benchmark.datasets.io.path_index import iter_disk_sorted_files


class DatasetReadError(DatasetPreparationError, ValueError):
    default_code = "dataset_read_error"


@dataclass(frozen=True, slots=True)
class RawRecord:
    value: object
    source_ref: str


class JsonlReader:
    name = "jsonl"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as error:
                    raise DatasetReadError(
                        f"failed to decode {path} line {line_number}: {error.msg}"
                    ) from error
                yield RawRecord(value=value, source_ref=f"{path}:{line_number}")


class JsonArrayReader:
    name = "json-array"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("rb") as stream:
            try:
                for index, value in enumerate(ijson.items(stream, "item")):
                    yield RawRecord(value=value, source_ref=f"{path}:$[{index}]")
            except (ijson.JSONError, ValueError) as error:
                raise DatasetReadError(f"failed to decode {path}: {error}") from error


class JsonDocumentReader:
    name = "json-document"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        root = _json_root(path)
        if root == b"[":
            yield from JsonArrayReader().read(path)
            return
        if root != b"{":
            raise DatasetReadError(f"JSON document must contain an object or array: {path}")
        with path.open("rb") as stream:
            try:
                values = ijson.items(stream, "")
                value = next(values)
                yield RawRecord(value, f"{path}:$")
                if next(values, None) is not None:
                    raise DatasetReadError(f"multiple JSON roots found: {path}")
            except DatasetReadError:
                raise
            except (ijson.JSONError, StopIteration, ValueError) as error:
                raise DatasetReadError(f"failed to decode {path}: {error}") from error


class DirectoryReader:
    name = "directory"
    version = "2"
    _SUPPORTED = {".json", ".jsonl", ".csv", ".xlsx", ".parquet", ".arrow"}

    def __init__(self, *, batch_rows: int = 1024) -> None:
        self.batch_rows = batch_rows

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        if not path.is_dir():
            raise DatasetReadError(f"dataset directory does not exist: {path}")
        files = iter_disk_sorted_files(path, numeric_names=True, suffixes=self._SUPPORTED)
        first = next(files, None)
        if first is None:
            raise DatasetReadError(f"no supported dataset files found: {path}")
        for file in chain((first,), files):
            suffix = file.suffix.lower()
            if suffix == ".json":
                reader = JsonDocumentReader()
            elif suffix == ".jsonl":
                reader = JsonlReader()
            elif suffix == ".csv":
                reader = CsvReader()
            elif suffix == ".xlsx":
                reader = XlsxReader()
            elif suffix == ".parquet":
                reader = ParquetReader(batch_rows=self.batch_rows)
            else:
                reader = ArrowReader(batch_rows=self.batch_rows)
            try:
                yield from reader.read(file)
            finally:
                # JSON document parsers allocate per-file object graphs. Reclaim
                # them before advancing through a large directory source.
                gc.collect()


def _json_root(path: Path) -> bytes:
    with path.open("rb") as stream:
        while byte := stream.read(1):
            if not byte.isspace():
                return byte
    raise DatasetReadError(f"JSON document is empty: {path}")


class CsvReader:
    name = "csv"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("r", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise DatasetReadError(f"CSV has no header: {path}")
            for line_number, row in enumerate(reader, start=2):
                yield RawRecord(dict(row), f"{path}:{line_number}")


class XlsxReader:
    name = "xlsx"
    version = "1"

    def __init__(self, *, sheet_name: str | None = None) -> None:
        self.sheet_name = sheet_name

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        try:
            import openpyxl
        except ImportError as error:
            raise RuntimeError("XLSX support requires the datasets extra") from error
        path = Path(source)
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = workbook[self.sheet_name] if self.sheet_name is not None else workbook.active
            rows = sheet.iter_rows(values_only=True)
            header_row = next(rows, None)
            if header_row is None:
                raise DatasetReadError(f"XLSX sheet is empty: {path}")
            headers = tuple(str(value) if value is not None else "" for value in header_row)
            if any(not value for value in headers) or len(set(headers)) != len(headers):
                raise DatasetReadError(f"XLSX header must be non-empty and unique: {path}")
            for row_number, values in enumerate(rows, start=2):
                yield RawRecord(
                    dict(zip(headers, values)),
                    f"{path}:{sheet.title}!{row_number}",
                )
        finally:
            workbook.close()


class ParquetReader:
    name = "parquet"
    version = "1"

    def __init__(self, *, batch_rows: int = 1024) -> None:
        if batch_rows <= 0:
            raise ValueError("Parquet batch_rows must be positive")
        self.batch_rows = batch_rows
        self.max_batch_rows_seen = 0

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        try:
            import pyarrow.parquet as parquet
        except ImportError as error:
            raise RuntimeError("Parquet support requires the datasets extra") from error
        path = Path(source)
        files = iter_disk_sorted_files(path, suffixes={".parquet"}) if path.is_dir() else (path,)
        found = False
        for file in files:
            found = True
            row_number = 0
            for batch in parquet.ParquetFile(file).iter_batches(batch_size=self.batch_rows):
                self.max_batch_rows_seen = max(self.max_batch_rows_seen, batch.num_rows)
                for row in _batch_rows(batch):
                    row_number += 1
                    yield RawRecord(row, f"{file}:row-{row_number}")
        if not found:
            raise DatasetReadError(f"no Parquet files found: {path}")


class ArrowReader:
    name = "arrow"
    version = "1"

    def __init__(self, *, batch_rows: int = 1024) -> None:
        if batch_rows <= 0:
            raise ValueError("Arrow batch_rows must be positive")
        self.batch_rows = batch_rows
        self.max_batch_rows_seen = 0

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        try:
            import pyarrow as arrow
            import pyarrow.ipc as ipc
        except ImportError as error:
            raise RuntimeError("Arrow support requires the datasets extra") from error
        path = Path(source)
        files = iter_disk_sorted_files(path, suffixes={".arrow"}) if path.is_dir() else (path,)
        found = False
        for file in files:
            found = True
            row_number = 0
            with arrow.memory_map(str(file), "r") as stream:
                try:
                    reader = ipc.open_stream(stream)
                    batches = iter(reader)
                except arrow.ArrowInvalid:
                    stream.seek(0)
                    reader = ipc.open_file(stream)
                    batches = (
                        reader.get_batch(index) for index in range(reader.num_record_batches)
                    )
                for batch in batches:
                    for offset in range(0, batch.num_rows, self.batch_rows):
                        bounded = batch.slice(offset, self.batch_rows)
                        self.max_batch_rows_seen = max(self.max_batch_rows_seen, bounded.num_rows)
                        for row in _batch_rows(bounded):
                            row_number += 1
                            yield RawRecord(row, f"{file}:row-{row_number}")
        if not found:
            raise DatasetReadError(f"no Arrow files found: {path}")


class HuggingFaceReader:
    name = "huggingface"
    version = "1"
    _MAX_MANIFEST_BYTES = 64 * 1024

    def __init__(self, *, loader=None) -> None:
        self._loader = loader
        self._cached = {}

    def prepare_source(self, source: str | Path) -> None:
        manifest = _read_huggingface_manifest(Path(source), self._MAX_MANIFEST_BYTES)
        from perf_benchmark.resources.datasets import acquire_dataset_artifact

        self._cached[Path(source).resolve()] = acquire_dataset_artifact(manifest)

    def source_dependencies(self, source: str | Path) -> tuple[Path, ...]:
        cached = self._cached.get(Path(source).resolve())
        return () if cached is None else (cached.path,)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        manifest = _read_huggingface_manifest(path, self._MAX_MANIFEST_BYTES)
        dataset = _manifest_text(manifest, "dataset")
        split = _manifest_text(manifest, "split")
        revision = _manifest_text(manifest, "revision")
        subset = manifest.get("subset")
        if subset is not None and (not isinstance(subset, str) or not subset):
            raise DatasetReadError("HuggingFace manifest subset must be non-empty text")
        cached = self._cached.get(path.resolve())
        if cached is not None:
            source_name = (
                f"{cached.hub}://{dataset}/{subset or '-'}/{split}@{cached.resolved_revision}"
            )
            for index, record in enumerate(JsonlReader().read(cached.path), start=1):
                yield RawRecord(record.value, f"{source_name}#row-{index}")
            return
        loader = self._loader or _huggingface_loader()
        options = {
            "split": split,
            "revision": revision,
            "streaming": True,
        }
        rows = (
            loader(dataset, subset, **options) if subset is not None else loader(dataset, **options)
        )
        source_name = f"hf://{dataset}/{subset or '-'}/{split}@{revision}"
        for index, row in enumerate(rows, start=1):
            yield RawRecord(row, f"{source_name}#row-{index}")


def _batch_rows(batch):
    names = batch.schema.names
    columns = [batch.column(index) for index in range(batch.num_columns)]
    for row_index in range(batch.num_rows):
        yield {
            name: columns[column_index][row_index].as_py()
            for column_index, name in enumerate(names)
        }


def _manifest_text(manifest: dict, field: str) -> str:
    value = manifest.get(field)
    if not isinstance(value, str) or not value:
        raise DatasetReadError(f"HuggingFace manifest {field} must be non-empty text")
    return value


def _read_huggingface_manifest(path: Path, limit: int) -> dict:
    if path.stat().st_size > limit:
        raise DatasetReadError(f"HuggingFace source manifest is too large: {path}")
    try:
        with path.open("r", encoding="utf-8") as stream:
            manifest = json.load(stream)
    except json.JSONDecodeError as error:
        raise DatasetReadError(
            f"failed to decode HuggingFace source manifest {path}: {error.msg}"
        ) from error
    if not isinstance(manifest, dict):
        raise DatasetReadError("HuggingFace source manifest must be an object")
    return manifest


def _huggingface_loader():
    try:
        from datasets import load_dataset
    except ImportError as error:
        raise RuntimeError("HuggingFace sources require the huggingface extra") from error
    return load_dataset


# Compatibility re-export; delayed to avoid the reader/synthetic-reader import cycle.
from perf_benchmark.datasets.io.synthetic_reader import (  # noqa: E402
    SyntheticTokenReader as SyntheticTokenReader,
)
