from __future__ import annotations

import csv
import gc
import hashlib
import importlib
import json
import os
import resource
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from collections.abc import Mapping
from itertools import chain
from pathlib import Path
from typing import Iterator

import ijson
import pyarrow as pa

from perf_benchmark.core.errors import (
    AcquisitionAttempt,
    DatasetPreparationError,
    DatasetSourceChangedError,
    ResourceAttemptsError,
)
from perf_benchmark.core.resource_identity import (
    modelscope_revision_evidence,
    revision_evidence,
)
from perf_benchmark.datasets.batches import raw_json_batch
from perf_benchmark.datasets.batches import normalized_values_batch
from perf_benchmark.datasets.io.path_index import iter_disk_sorted_files, iter_files


class DatasetReadError(DatasetPreparationError, ValueError):
    default_code = "dataset_read_error"


@dataclass(frozen=True, slots=True)
class RawRecord:
    value: object
    source_ref: str


class _OfficialLocalFileMixin:
    def prepare_source(self, source: str | Path) -> None:
        path = Path(source).resolve()
        state = _try_local_standard_sdk((path,))
        if state is not None:
            self._official_file_source = (path, state)

    def _official_state(self, source: str | Path) -> _OfficialDatasetState | None:
        value = getattr(self, "_official_file_source", None)
        if value is None or value[0] != Path(source).resolve():
            return None
        return value[1]

    def source_identity(self, source: str | Path):
        state = self._official_state(source)
        return None if state is None else state.provenance

    def source_provenance(self, source: str | Path):
        state = self._official_state(source)
        if state is not None:
            return state.provenance
        path = Path(source).resolve()
        return _local_standard_provenance((path,), loader=self.name)


class JsonlReader(_OfficialLocalFileMixin):
    name = "jsonl"
    version = "1"

    def read_batches(
        self,
        source: str | Path,
        *,
        batch_rows: int,
        batch_bytes: int,
    ):
        official = self._official_state(source)
        if official is not None:
            yield from _official_raw_batches(official, batch_rows, batch_bytes)
            return
        path = Path(source)
        source_refs: list[str] = []
        values: list[str] = []
        buffered_bytes = 0
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    json.loads(line)
                except json.JSONDecodeError as error:
                    raise DatasetReadError(
                        f"failed to decode {path} line {line_number}: {error.msg}"
                    ) from error
                encoded_bytes = len(line.encode("utf-8"))
                if values and (len(values) >= batch_rows or buffered_bytes + encoded_bytes > batch_bytes):
                    yield raw_json_batch(source_refs, values)
                    source_refs, values, buffered_bytes = [], [], 0
                source_refs.append(f"{path}:{line_number}")
                values.append(line)
                buffered_bytes += encoded_bytes
            if values:
                yield raw_json_batch(source_refs, values)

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


class JsonArrayReader(_OfficialLocalFileMixin):
    name = "json-array"
    version = "1"

    def read_batches(
        self, source: str | Path, *, batch_rows: int, batch_bytes: int
    ):
        official = self._official_state(source)
        if official is not None:
            yield from _official_raw_batches(official, batch_rows, batch_bytes)
            return
        yield from _records_to_raw_batches(self.read(source), batch_rows, batch_bytes)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("rb") as stream:
            try:
                for index, value in enumerate(ijson.items(stream, "item")):
                    yield RawRecord(value=value, source_ref=f"{path}:$[{index}]")
            except (ijson.JSONError, ValueError) as error:
                raise DatasetReadError(f"failed to decode {path}: {error}") from error


class JsonDocumentReader(_OfficialLocalFileMixin):
    name = "json-document"
    version = "1"

    def read_batches(
        self, source: str | Path, *, batch_rows: int, batch_bytes: int
    ):
        official = self._official_state(source)
        if official is not None:
            yield from _official_raw_batches(official, batch_rows, batch_bytes)
            return
        yield from _records_to_raw_batches(self.read(source), batch_rows, batch_bytes)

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
    version = "3"
    _SUPPORTED = {".json", ".jsonl", ".csv", ".xlsx", ".parquet", ".arrow"}
    _FORMAT_SUFFIX = {
        "json": ".json",
        "jsonl": ".jsonl",
        "csv": ".csv",
        "xlsx": ".xlsx",
        "parquet": ".parquet",
        "arrow": ".arrow",
    }

    def __init__(
        self,
        *,
        batch_rows: int = 1024,
        memory_budget_mb: int = 512,
        selected_format: str | None = None,
    ) -> None:
        self.batch_rows = batch_rows
        self.memory_budget_mb = memory_budget_mb
        self.selected_format = selected_format
        self._official_sources: dict[Path, _OfficialDatasetState] = {}
        self._source_file_cache: dict[Path, tuple[Path, ...]] = {}
        self.effective_concurrency = 1

    def prepare_source(self, source: str | Path) -> None:
        path = Path(source).resolve()
        if not _is_huggingface_saved_dataset(path):
            if _is_hub_snapshot(path):
                official = _try_local_snapshot_sdk(path)
                if official is not None:
                    self._official_sources[path] = official
                return
            files = tuple(self._selection_files(path))
            self._source_file_cache[path] = files
            official = _try_local_standard_sdk(files)
            if official is not None:
                self._official_sources[path] = official
            return
        try:
            sdk = importlib.import_module("datasets")
        except ImportError as error:
            raise DatasetReadError(
                "recognized HuggingFace save_to_disk layout requires the datasets package"
            ) from error
        try:
            rows = sdk.load_from_disk(str(path), keep_in_memory=False)
        except Exception as error:
            raise DatasetReadError(
                f"failed to load recognized HuggingFace save_to_disk layout: {path}"
            ) from error
        self._official_sources[path] = _OfficialDatasetState(
            rows=rows,
            source_name=f"huggingface-local://{path.name}",
            provenance={
                "kind": "local-dataset",
                "provider": "huggingface",
                "sdk": "datasets",
                "sdk_version": str(getattr(sdk, "__version__", "unknown")),
                "layout": "save-to-disk",
                "artifact_identity": _local_artifact_identity(path),
                "cache_identity": "local-source",
            },
        )

    def source_identity(self, source: str | Path):
        state = self._official_sources.get(Path(source).resolve())
        return None if state is None else state.provenance

    def source_provenance(self, source: str | Path):
        state = self._official_sources.get(Path(source).resolve())
        if state is not None:
            return state.provenance
        path = Path(source).resolve()
        files = self._source_file_cache.get(path) or self.source_files(path)
        return _local_standard_provenance(files, loader=self.name)

    def source_files(
        self,
        source: str | Path,
        *,
        refresh: bool = False,
    ) -> tuple[Path, ...]:
        path = Path(source).resolve()
        if path in self._official_sources:
            scanner = iter_files if refresh else iter_disk_sorted_files
            return tuple(scanner(path, recursive=True))
        if not refresh and path in self._source_file_cache:
            return self._source_file_cache[path]
        files = tuple(
            self._selection_files_unordered(path)
            if refresh
            else self._selection_files(path)
        )
        if not refresh:
            self._source_file_cache[path] = files
        return files

    def read_batches(
        self,
        source: str | Path,
        *,
        batch_rows: int,
        batch_bytes: int,
    ):
        path = Path(source)
        official = self._official_sources.get(path.resolve())
        if official is not None:
            yield from _official_raw_batches(official, batch_rows, batch_bytes)
            return
        files = self._selection_files(path)
        suffixes = {file.suffix.lower() for file in files}
        if len(suffixes) != 1:
            formats = ", ".join(sorted(suffix.lstrip(".") for suffix in suffixes))
            raise DatasetReadError(
                f"multiple dataset formats found under {path}: {formats}; configure one format"
            )
        suffix = next(iter(suffixes))
        if suffix not in {".json", ".jsonl"}:
            yield from self._fallback_batches(files, batch_rows, batch_bytes)
            return
        yield from self._duckdb_json_batches(path, files, batch_rows, batch_bytes)

    def read_normalized_batches(
        self,
        source: str | Path,
        normalizer,
        *,
        batch_rows: int,
        batch_bytes: int,
    ):
        path = Path(source)
        official = self._official_sources.get(path.resolve())
        if official is not None:
            for batch in _official_raw_batches(official, batch_rows, batch_bytes):
                yield normalizer.normalize_batch(batch)
            return
        files = list(self.source_files(path))
        suffixes = {file.suffix.lower() for file in files}
        if len(suffixes) != 1:
            formats = ", ".join(sorted(suffix.lstrip(".") for suffix in suffixes))
            raise DatasetReadError(
                f"multiple dataset formats found under {path}: {formats}; configure one format"
            )
        if suffixes == {".json"} and len(files) > 1 and hasattr(
            normalizer, "normalize_json"
        ):
            yield from self._parallel_json_normalized_batches(
                path, files, normalizer, batch_rows, batch_bytes
            )
            return
        for batch in self.read_batches(
            source, batch_rows=batch_rows, batch_bytes=batch_bytes
        ):
            yield normalizer.normalize_batch(batch)

    def _parallel_json_normalized_batches(
        self,
        root: Path,
        files: list[Path],
        normalizer,
        batch_rows: int,
        batch_bytes: int,
    ):
        workers = max(
            1,
            min(os.cpu_count() or 1, 8, self.memory_budget_mb // 32, len(files)),
        )
        self.effective_concurrency = workers
        buffered: list[tuple[int, tuple[object, ...]]] = []
        buffered_bytes = 0

        def load(source_ordinal: int, file: Path):
            source_ref = f"{file.relative_to(root).as_posix()}:$"
            return source_ordinal, normalizer.normalize_json(file.read_bytes(), source_ref)

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dataset-json") as pool:
            for offset in range(0, len(files), workers * 2):
                futures = {
                    pool.submit(load, source_ordinal, file): file
                    for source_ordinal, file in enumerate(
                        files[offset : offset + workers * 2], start=offset
                    )
                }
                for future in as_completed(futures):
                    try:
                        source_ordinal, row = future.result()
                    except OSError as error:
                        file = futures[future]
                        raise DatasetSourceChangedError(
                            f"dataset source changed during load: {file}",
                            context={
                                "source": str(root.resolve()),
                                "reason": "selected file changed during load",
                            },
                        ) from error
                    row_bytes = len(row[9]) + len(row[10])
                    if buffered and (
                        len(buffered) >= batch_rows
                        or buffered_bytes + row_bytes > batch_bytes
                    ):
                        yield _normalized_batch_with_source_ordinals(buffered)
                        buffered, buffered_bytes = [], 0
                    buffered.append((source_ordinal, row))
                    buffered_bytes += row_bytes
        if buffered:
            yield _normalized_batch_with_source_ordinals(buffered)

    def _selection_files(self, path: Path) -> list[Path]:
        if not path.is_dir():
            raise DatasetReadError(f"dataset directory does not exist: {path}")
        suffixes = (
            self._SUPPORTED
            if self.selected_format is None
            else {self._FORMAT_SUFFIX[self.selected_format]}
        )
        files = [
            file
            for file in iter_disk_sorted_files(
                path,
                recursive=True,
                suffixes=suffixes,
            )
            if not any(part.startswith(".") for part in file.relative_to(path).parts)
        ]
        return self._validate_selection_files(path, files)

    def _selection_files_unordered(self, path: Path) -> list[Path]:
        if not path.is_dir():
            raise DatasetReadError(f"dataset directory does not exist: {path}")
        suffixes = (
            self._SUPPORTED
            if self.selected_format is None
            else {self._FORMAT_SUFFIX[self.selected_format]}
        )
        files = [
            file
            for file in iter_files(path, recursive=True)
            if file.suffix.lower() in suffixes
            and not any(part.startswith(".") for part in file.relative_to(path).parts)
        ]
        return self._validate_selection_files(path, files)

    def _validate_selection_files(self, path: Path, files: list[Path]) -> list[Path]:
        if not files:
            qualifier = (
                "supported"
                if self.selected_format is None
                else self.selected_format
            )
            raise DatasetReadError(f"no {qualifier} dataset files found: {path}")
        if self.selected_format is None:
            suffixes_found = {file.suffix.lower() for file in files}
            if len(suffixes_found) != 1:
                formats = ", ".join(
                    sorted(suffix.lstrip(".") for suffix in suffixes_found)
                )
                raise DatasetReadError(
                    f"multiple dataset formats found under {path}: {formats}; "
                    "configure one format"
                )
        return files

    def _duckdb_json_batches(
        self,
        root: Path,
        files: list[Path],
        batch_rows: int,
        batch_bytes: int,
    ):
        try:
            import duckdb
        except ImportError as error:
            raise DatasetReadError(
                "JSON directory loading requires the installed duckdb package"
            ) from error

        connection = self._duckdb_connection(duckdb)
        try:
            for window in self._file_windows(files):
                relation = connection.sql(
                    "SELECT filename, json FROM read_json_objects(?, format='auto', filename=true)",
                    params=[[str(file) for file in window]],
                )
                for batch in relation.to_arrow_reader(batch_rows):
                    source_refs = [
                        f"{Path(value.as_py()).relative_to(root).as_posix()}:$"
                        for value in batch.column("filename")
                    ]
                    values = [value.as_py() for value in batch.column("json")]
                    yield from _bounded_raw_json_batches(
                        source_refs, values, batch_rows, batch_bytes
                    )
        finally:
            connection.close()

    def _duckdb_connection(self, duckdb):
        connection = duckdb.connect()
        engine_memory_mb = max(
            64,
            min(self.memory_budget_mb * 3 // 4, self.memory_budget_mb - 64),
        )
        connection.execute(f"SET memory_limit='{engine_memory_mb}MB'")
        self.effective_concurrency = max(1, min(os.cpu_count() or 1, 2))
        connection.execute(f"SET threads={self.effective_concurrency}")
        connection.execute("SET preserve_insertion_order=false")
        return connection

    def _file_windows(self, files: list[Path]):
        cpu_limit = max(1, (os.cpu_count() or 1) * 2)
        memory_limit = max(1, self.memory_budget_mb // 32)
        try:
            fd_limit = max(1, (resource.getrlimit(resource.RLIMIT_NOFILE)[0] - 64) // 2)
        except (OSError, ValueError):
            fd_limit = cpu_limit
        max_files = max(1, min(cpu_limit, memory_limit, fd_limit))
        max_bytes = max(1024 * 1024, self.memory_budget_mb * 1024 * 1024 // 8)
        window: list[Path] = []
        window_bytes = 0
        for file in files:
            size = file.stat().st_size
            if window and (len(window) >= max_files or window_bytes + size > max_bytes):
                yield window
                window, window_bytes = [], 0
            window.append(file)
            window_bytes += size
        if window:
            yield window

    def _fallback_batches(self, files: list[Path], batch_rows: int, batch_bytes: int):
        source_refs: list[str] = []
        values: list[str] = []
        for file in files:
            for record in self._reader_for(file).read(file):
                source_refs.append(record.source_ref)
                values.append(json.dumps(record.value, ensure_ascii=False, separators=(",", ":")))
                if len(values) >= batch_rows:
                    yield from _bounded_raw_json_batches(
                        source_refs, values, batch_rows, batch_bytes
                    )
                    source_refs, values = [], []
        if values:
            yield from _bounded_raw_json_batches(source_refs, values, batch_rows, batch_bytes)

    def _reader_for(self, file: Path):
        suffix = file.suffix.lower()
        reader_type = {
            ".json": JsonDocumentReader,
            ".jsonl": JsonlReader,
            ".csv": CsvReader,
            ".xlsx": XlsxReader,
            ".parquet": ParquetReader,
            ".arrow": ArrowReader,
        }[suffix]
        options = {"batch_rows": self.batch_rows} if suffix in {".parquet", ".arrow"} else {}
        return reader_type(**options)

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
            reader_type = {
                ".json": JsonDocumentReader,
                ".jsonl": JsonlReader,
                ".csv": CsvReader,
                ".xlsx": XlsxReader,
                ".parquet": ParquetReader,
                ".arrow": ArrowReader,
            }[suffix]
            options = {"batch_rows": self.batch_rows} if suffix in {".parquet", ".arrow"} else {}
            reader = reader_type(**options)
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


class CsvReader(_OfficialLocalFileMixin):
    name = "csv"
    version = "1"

    def read_batches(
        self, source: str | Path, *, batch_rows: int, batch_bytes: int
    ):
        official = self._official_state(source)
        if official is not None:
            yield from _official_raw_batches(official, batch_rows, batch_bytes)
            return
        yield from _records_to_raw_batches(self.read(source), batch_rows, batch_bytes)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("r", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise DatasetReadError(f"CSV has no header: {path}")
            for line_number, row in enumerate(reader, start=2):
                yield RawRecord(dict(row), f"{path}:{line_number}")


class XlsxReader(_OfficialLocalFileMixin):
    name = "xlsx"
    version = "1"

    def __init__(self, *, sheet_name: str | None = None) -> None:
        self.sheet_name = sheet_name

    def read_batches(
        self, source: str | Path, *, batch_rows: int, batch_bytes: int
    ):
        official = self._official_state(source)
        if official is not None:
            yield from _official_raw_batches(official, batch_rows, batch_bytes)
            return
        yield from _records_to_raw_batches(self.read(source), batch_rows, batch_bytes)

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


class _BatchedReader:
    def __init__(self, *, batch_rows: int = 1024) -> None:
        if batch_rows <= 0:
            raise ValueError(f"{self.name.title()} batch_rows must be positive")
        self.batch_rows = batch_rows
        self.max_batch_rows_seen = 0


class ParquetReader(_OfficialLocalFileMixin, _BatchedReader):
    name = "parquet"
    version = "1"

    def read_batches(
        self, source: str | Path, *, batch_rows: int, batch_bytes: int
    ):
        official = self._official_state(source)
        if official is not None:
            yield from _official_raw_batches(official, batch_rows, batch_bytes)
            return
        yield from _records_to_raw_batches(self.read(source), batch_rows, batch_bytes)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        try:
            import pyarrow.parquet as parquet
        except ImportError as error:
            raise RuntimeError("Parquet support requires the datasets extra") from error
        files = _columnar_files(source, ".parquet", "Parquet")
        for file in files:
            row_number = 0
            for batch in parquet.ParquetFile(file).iter_batches(batch_size=self.batch_rows):
                self.max_batch_rows_seen = max(self.max_batch_rows_seen, batch.num_rows)
                for row in _batch_rows(batch):
                    row_number += 1
                    yield RawRecord(row, f"{file}:row-{row_number}")


class ArrowReader(_OfficialLocalFileMixin, _BatchedReader):
    name = "arrow"
    version = "1"

    def read_batches(
        self, source: str | Path, *, batch_rows: int, batch_bytes: int
    ):
        official = self._official_state(source)
        if official is not None:
            yield from _official_raw_batches(official, batch_rows, batch_bytes)
            return
        yield from _records_to_raw_batches(self.read(source), batch_rows, batch_bytes)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        try:
            import pyarrow as arrow
            import pyarrow.ipc as ipc
        except ImportError as error:
            raise RuntimeError("Arrow support requires the datasets extra") from error
        files = _columnar_files(source, ".arrow", "Arrow")
        for file in files:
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


def _columnar_files(source: str | Path, suffix: str, label: str):
    path = Path(source)
    files = iter_disk_sorted_files(path, suffixes={suffix}) if path.is_dir() else iter((path,))
    first = next(files, None)
    if first is None:
        raise DatasetReadError(f"no {label} files found: {path}")
    return chain((first,), files)


class HuggingFaceReader:
    name = "huggingface"
    version = "2"
    _MAX_MANIFEST_BYTES = 64 * 1024

    def __init__(self) -> None:
        self._cached = {}

    def prepare_source(self, source: str | Path) -> None:
        manifest = _read_json_object(
            Path(source), self._MAX_MANIFEST_BYTES, "HuggingFace source"
        )
        if "provider_chain" not in manifest:
            raise DatasetReadError(
                "legacy inline Hub Dataset descriptors are not supported; configure dataset.path"
            )
        self._cached[Path(source).resolve()] = _load_hub_dataset(manifest)

    def source_dependencies(self, source: str | Path) -> tuple[Path, ...]:
        return ()

    def source_identity(self, source: str | Path):
        cached = self._cached.get(Path(source).resolve())
        return cached.provenance if cached is not None else None

    def source_provenance(self, source: str | Path):
        cached = self._cached.get(Path(source).resolve())
        return {} if cached is None else cached.provenance

    def read_batches(
        self,
        source: str | Path,
        *,
        batch_rows: int,
        batch_bytes: int,
    ):
        cached = self._cached.get(Path(source).resolve())
        if cached is None:
            raise DatasetReadError("Hub Dataset source must be prepared before reading")
        yield from _official_raw_batches(cached, batch_rows, batch_bytes)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        cached = self._cached.get(Path(source).resolve())
        if cached is None:
            raise DatasetReadError("HuggingFace source must be prepared before reading")
        for index, row in enumerate(cached.rows, start=1):
            yield RawRecord(_official_row(row), f"{cached.source_name}#row-{index}")


@dataclass(frozen=True, slots=True)
class _OfficialDatasetState:
    rows: object
    source_name: str
    provenance: Mapping[str, object]


def _load_hub_dataset(manifest: Mapping[str, object]) -> _OfficialDatasetState:
    providers = tuple(manifest.get("provider_chain") or ("huggingface", "modelscope"))
    attempts = []
    for index, provider in enumerate(providers):
        try:
            if provider == "huggingface":
                state = _load_huggingface_hub_dataset(manifest)
            elif provider == "modelscope":
                state = _load_modelscope_hub_dataset(manifest)
            else:
                raise ValueError(f"unsupported Dataset provider {provider!r}")
            if not attempts:
                return state
            provenance = {
                **state.provenance,
                "provider_attempts": tuple(
                    {
                        "provider": attempt.hub,
                        "stage": attempt.stage,
                        "code": attempt.code,
                    }
                    for attempt in attempts
                ),
            }
            return _OfficialDatasetState(state.rows, state.source_name, provenance)
        except DatasetReadError:
            raise
        except Exception:
            attempts.append(
                AcquisitionAttempt(
                    str(provider),
                    "load",
                    "resource_acquisition_error",
                    "next-hub" if index + 1 < len(providers) else None,
                )
            )
    raise ResourceAttemptsError(tuple(attempts), resource_kind="dataset")


def _load_huggingface_hub_dataset(
    manifest: Mapping[str, object],
) -> _OfficialDatasetState:
    sdk = importlib.import_module("datasets")
    hub = importlib.import_module("huggingface_hub")
    resource_id = _manifest_text(dict(manifest), "dataset")
    requested = manifest.get("revision")
    requested_revision = None if requested in (None, "default") else str(requested)
    metadata = hub.HfApi().dataset_info(
        repo_id=resource_id,
        revision=requested_revision,
    )
    evidence = revision_evidence(
        "default" if requested_revision is None else requested_revision,
        getattr(metadata, "sha", None),
    )
    subset = _sdk_variant(
        "subset",
        manifest.get("subset"),
        sdk.get_dataset_config_names(resource_id, revision=evidence.resolved_revision),
    )
    split = _sdk_variant(
        "split",
        manifest.get("split"),
        sdk.get_dataset_split_names(
            resource_id,
            subset,
            revision=evidence.resolved_revision,
        ),
    )
    rows = sdk.load_dataset(
        resource_id,
        subset,
        split=split,
        revision=evidence.resolved_revision,
        streaming=True,
    )
    provenance = {
        "kind": "hub-dataset",
        "provider": "huggingface",
        "resource_id": resource_id,
        "resolved_revision": evidence.resolved_revision,
        "sdk": "datasets",
        "sdk_version": str(getattr(sdk, "__version__", "unknown")),
        "subset": subset,
        "split": split,
        "artifact_layout": "sdk-native-stream",
        "artifact_identity": (
            f"huggingface://{resource_id}/{subset}/{split}@{evidence.resolved_revision}"
        ),
        "cache_identity": _sdk_cache_identity(
            "huggingface", resource_id, evidence.resolved_revision, subset, split
        ),
    }
    return _OfficialDatasetState(
        rows,
        f"huggingface://{resource_id}/{subset}/{split}@{evidence.resolved_revision}",
        provenance,
    )


def _load_modelscope_hub_dataset(
    manifest: Mapping[str, object],
) -> _OfficialDatasetState:
    sdk = importlib.import_module("modelscope")
    api_module = importlib.import_module("modelscope.hub.api")
    dataset_module = importlib.import_module("modelscope.msdatasets")
    resource_id = _manifest_text(dict(manifest), "dataset")
    requested = manifest.get("revision")
    requested_revision = None if requested in (None, "default") else str(requested)
    metadata = api_module.HubApi().get_dataset_info(
        resource_id,
        revision=requested_revision,
    )
    evidence = modelscope_revision_evidence(
        "default" if requested_revision is None else requested_revision,
        metadata,
    )
    subset = manifest.get("subset")
    split = manifest.get("split")
    options = {
        "version": evidence.resolved_revision,
        "use_streaming": True,
        "subset_name": subset,
        "split": split,
    }
    rows = dataset_module.MsDataset.load(
        resource_id,
        **{key: value for key, value in options.items() if value is not None},
    )
    provenance = {
        "kind": "hub-dataset",
        "provider": "modelscope",
        "resource_id": resource_id,
        "resolved_revision": evidence.resolved_revision,
        "sdk": "modelscope",
        "sdk_version": str(getattr(sdk, "__version__", "unknown")),
        "subset": subset,
        "split": split,
        "artifact_layout": "sdk-native-stream",
        "artifact_identity": (
            f"modelscope://{resource_id}/{subset or '-'}/{split or '-'}"
            f"@{evidence.resolved_revision}"
        ),
        "cache_identity": _sdk_cache_identity(
            "modelscope", resource_id, evidence.resolved_revision, subset, split
        ),
    }
    return _OfficialDatasetState(
        rows,
        f"modelscope://{resource_id}/{subset or '-'}/{split or '-'}@{evidence.resolved_revision}",
        provenance,
    )


def _sdk_variant(label: str, configured: object, choices) -> str:
    values = tuple(dict.fromkeys(str(value) for value in choices))
    if configured not in (None, ""):
        selected = str(configured)
        if values and selected not in values:
            raise DatasetReadError(
                f"Dataset {label} {selected!r} is not available; choices: {', '.join(values)}"
            )
        return selected
    if len(values) == 1:
        return values[0]
    if not values:
        raise DatasetReadError(f"Dataset SDK reported no {label} choices")
    raise DatasetReadError(
        f"Dataset has multiple {label}s; explicitly select one of: {', '.join(values)}"
    )


def _official_raw_batches(
    state: _OfficialDatasetState,
    batch_rows: int,
    batch_bytes: int,
):
    source_refs: list[str] = []
    values: list[str] = []
    buffered = 0
    for index, item in enumerate(state.rows, start=1):
        value = json.dumps(
            _official_row(item),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        source_ref = f"{state.source_name}#row-{index}"
        size = len(source_ref.encode("utf-8")) + len(value.encode("utf-8"))
        if values and (len(values) >= batch_rows or buffered + size > batch_bytes):
            yield raw_json_batch(source_refs, values)
            source_refs, values, buffered = [], [], 0
        source_refs.append(source_ref)
        values.append(value)
        buffered += size
    if values:
        yield raw_json_batch(source_refs, values)


def _official_row(value: object) -> Mapping[str, object]:
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    if not isinstance(value, Mapping):
        raise DatasetReadError("official Dataset SDK yielded a non-object row")
    return value


def _legacy_hub_source_name(cached) -> str:
    dataset = cached.identity["dataset"]
    subset = cached.identity["subset"]
    split = cached.identity["split"]
    return f"{cached.hub}://{dataset}/{subset or '-'}/{split}@{cached.resolved_revision}"


def _is_huggingface_saved_dataset(path: Path) -> bool:
    return path.is_dir() and (
        (path / "dataset_dict.json").is_file()
        or ((path / "state.json").is_file() and (path / "dataset_info.json").is_file())
    )


def _is_hub_snapshot(path: Path) -> bool:
    return path.is_dir() and (
        (path / ".gitattributes").is_file()
        or path.parent.name == "snapshots"
    )


def _try_local_snapshot_sdk(path: Path) -> _OfficialDatasetState | None:
    try:
        sdk = importlib.import_module("datasets")
        load_dataset = getattr(sdk, "load_dataset")
        rows = load_dataset(str(path), streaming=True)
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError):
        pass
    else:
        return _OfficialDatasetState(
            rows,
            f"huggingface-local://{path.name}",
            {
                "kind": "local-dataset",
                "provider": "huggingface",
                "sdk": "datasets",
                "sdk_version": str(getattr(sdk, "__version__", "unknown")),
                "layout": "hub-snapshot",
                "artifact_identity": _local_artifact_identity(path),
                "cache_identity": "local-source",
            },
        )
    try:
        sdk = importlib.import_module("modelscope")
        module = importlib.import_module("modelscope.msdatasets")
        rows = module.MsDataset.load(str(path), use_streaming=True)
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError):
        return None
    return _OfficialDatasetState(
        rows,
        f"modelscope-local://{path.name}",
        {
            "kind": "local-dataset",
            "provider": "modelscope",
            "sdk": "modelscope",
            "sdk_version": str(getattr(sdk, "__version__", "unknown")),
            "layout": "hub-snapshot",
            "artifact_identity": _local_artifact_identity(path),
            "cache_identity": "local-source",
        },
    )


def _try_local_standard_sdk(files: tuple[Path, ...]) -> _OfficialDatasetState | None:
    if not files:
        return None
    suffixes = {path.suffix.lower() for path in files}
    if len(suffixes) != 1:
        return None
    suffix = next(iter(suffixes))
    builder = {
        ".json": "json",
        ".jsonl": "json",
        ".csv": "csv",
        ".parquet": "parquet",
        ".arrow": "arrow",
    }.get(suffix)
    paths = [str(path.resolve()) for path in files]
    if builder is not None:
        try:
            sdk = importlib.import_module("datasets")
            loaded = sdk.load_dataset(builder, data_files=paths, streaming=True)
            rows = _probe_sdk_rows(loaded)
        except (ImportError, AttributeError, OSError, RuntimeError, TypeError, ValueError):
            pass
        else:
            return _OfficialDatasetState(
                rows,
                f"huggingface-local://{_files_identity(files)}",
                {
                    "kind": "local-dataset",
                    "provider": "huggingface",
                    "sdk": "datasets",
                    "sdk_version": str(getattr(sdk, "__version__", "unknown")),
                    "layout": "standard-files",
                    "format": suffix.lstrip("."),
                    "artifact_identity": _files_identity(files),
                    "cache_identity": "local-source",
                },
            )
    try:
        sdk = importlib.import_module("modelscope")
        module = importlib.import_module("modelscope.msdatasets")
        loaded = module.MsDataset.load(
            paths[0] if len(paths) == 1 else str(files[0].parent),
            use_streaming=True,
        )
        rows = _probe_sdk_rows(loaded)
    except (ImportError, AttributeError, OSError, RuntimeError, TypeError, ValueError):
        return None
    return _OfficialDatasetState(
        rows,
        f"modelscope-local://{_files_identity(files)}",
        {
            "kind": "local-dataset",
            "provider": "modelscope",
            "sdk": "modelscope",
            "sdk_version": str(getattr(sdk, "__version__", "unknown")),
            "layout": "standard-files",
            "format": suffix.lstrip("."),
            "artifact_identity": _files_identity(files),
            "cache_identity": "local-source",
        },
    )


def _probe_sdk_rows(loaded):
    if isinstance(loaded, Mapping):
        if len(loaded) != 1:
            raise ValueError("local SDK Dataset has multiple splits")
        loaded = next(iter(loaded.values()))
    iterator = iter(loaded)
    first = next(iterator, None)
    if first is None:
        return iter(())
    _official_row(first)
    return chain((first,), iterator)


def _files_identity(files: tuple[Path, ...]) -> str:
    value = "\0".join(str(path.resolve()) for path in files)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _local_standard_provenance(
    files: tuple[Path, ...], *, loader: str
) -> dict[str, object]:
    suffixes = {path.suffix.lower().lstrip(".") for path in files}
    return {
        "kind": "local-dataset",
        "provider": "local",
        "layout": "standard-files",
        "format": next(iter(suffixes)) if len(suffixes) == 1 else "mixed",
        "loader": loader,
        "artifact_identity": _files_identity(files),
        "cache_identity": "local-source",
    }


def _sdk_cache_identity(
    provider: str,
    resource_id: str,
    revision: str,
    subset: object,
    split: object,
) -> str:
    value = f"{provider}\0{resource_id}\0{revision}\0{subset}\0{split}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _local_artifact_identity(path: Path) -> str:
    return hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()


def _batch_rows(batch):
    names = batch.schema.names
    columns = [batch.column(index) for index in range(batch.num_columns)]
    for row_index in range(batch.num_rows):
        yield {
            name: columns[column_index][row_index].as_py()
            for column_index, name in enumerate(names)
        }


def _normalized_batch_with_source_ordinals(rows):
    batch = normalized_values_batch(row for _, row in rows)
    return batch.append_column(
        "source_ordinal",
        pa.array((source_ordinal for source_ordinal, _ in rows), type=pa.int64()),
    )


def _records_to_raw_batches(records, batch_rows: int, batch_bytes: int):
    source_refs: list[str] = []
    values: list[str] = []
    buffered = 0
    for record in records:
        value = json.dumps(record.value, ensure_ascii=False, separators=(",", ":"))
        size = len(record.source_ref.encode("utf-8")) + len(value.encode("utf-8"))
        if values and (len(values) >= batch_rows or buffered + size > batch_bytes):
            yield raw_json_batch(source_refs, values)
            source_refs, values, buffered = [], [], 0
        source_refs.append(record.source_ref)
        values.append(value)
        buffered += size
    if values:
        yield raw_json_batch(source_refs, values)


def _bounded_raw_json_batches(
    source_refs: list[str],
    values: list[str],
    batch_rows: int,
    batch_bytes: int,
):
    refs: list[str] = []
    rows: list[str] = []
    buffered = 0
    for source_ref, value in zip(source_refs, values):
        size = len(source_ref.encode("utf-8")) + len(value.encode("utf-8"))
        if rows and (len(rows) >= batch_rows or buffered + size > batch_bytes):
            yield raw_json_batch(refs, rows)
            refs, rows, buffered = [], [], 0
        refs.append(source_ref)
        rows.append(value)
        buffered += size
    if rows:
        yield raw_json_batch(refs, rows)


def _manifest_text(manifest: dict, field: str) -> str:
    value = manifest.get(field)
    if not isinstance(value, str) or not value:
        raise DatasetReadError(f"HuggingFace manifest {field} must be non-empty text")
    return value


def _read_json_object(path: Path, limit: int, label: str) -> dict:
    if path.stat().st_size > limit:
        raise DatasetReadError(f"{label} manifest is too large: {path}")
    try:
        with path.open("r", encoding="utf-8") as stream:
            manifest = json.load(stream)
    except json.JSONDecodeError as error:
        raise DatasetReadError(f"failed to decode {label} manifest {path}: {error.msg}") from error
    if not isinstance(manifest, dict):
        raise DatasetReadError(f"{label} manifest must be an object")
    return manifest
