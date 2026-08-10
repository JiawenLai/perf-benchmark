from __future__ import annotations

import json
import hashlib
import os
import queue
import threading
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileBatchLimits,
    ProfileInputBatch,
    ProfileBatchContext,
    source_record_batch,
)
from perf_benchmark.datasets.path_index import iter_disk_sorted_files


class LoaderError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class _LoadedRow:
    source_ref: str
    source_order: int
    value: Mapping[str, object]
    source_bytes: int


@dataclass(frozen=True, slots=True)
class DatasetProvenance:
    provider: str
    locator: str
    resolved_revision: str | None = None
    integrity: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class DatasetLoadingPlan:
    format: str
    memory_bytes: int
    batch_rows: int
    batch_bytes: int
    file_count: int
    file_window: int
    file_concurrency: int
    provider_buffer_rows: int


_FORMAT_SUFFIXES = {
    "json": ".json",
    "jsonl": ".jsonl",
    "csv": ".csv",
    "parquet": ".parquet",
    "arrow": ".arrow",
    "xlsx": ".xlsx",
}
_ROW_BYTE_ESTIMATES = {
    "json": 16 * 1024,
    "jsonl": 16 * 1024,
    "csv": 4 * 1024,
    "parquet": 8 * 1024,
    "arrow": 8 * 1024,
    "xlsx": 16 * 1024,
    "provider": 16 * 1024,
}
_WORKER_MEMORY_BYTES = {
    "json": 32 * 1024 * 1024,
    "jsonl": 32 * 1024 * 1024,
    "csv": 16 * 1024 * 1024,
    "parquet": 32 * 1024 * 1024,
    "arrow": 16 * 1024 * 1024,
    "xlsx": 64 * 1024 * 1024,
    "provider": 32 * 1024 * 1024,
}
_FILE_WINDOW_BYTES = {
    "json": 8 * 1024 * 1024,
    "jsonl": 8 * 1024 * 1024,
    "csv": 4 * 1024 * 1024,
    "parquet": 16 * 1024 * 1024,
    "arrow": 8 * 1024 * 1024,
    "xlsx": 32 * 1024 * 1024,
    "provider": 32 * 1024 * 1024,
}
_SERIAL_FORMATS = frozenset({"provider"})
_END_OF_FILE = object()


@dataclass(frozen=True, slots=True)
class _WorkerFailure:
    error: BaseException


class _InputBatchBuilder:
    def __init__(self, limits: ProfileBatchLimits) -> None:
        self.limits = limits
        self.rows: list[_LoadedRow] = []
        self.source_bytes = 0

    def add(
        self,
        source_ref: str,
        source_order: int,
        value: Mapping[str, object],
    ) -> Iterator[ProfileInputBatch]:
        source_bytes = len(
            json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")
        )
        if source_bytes > self.limits.max_bytes:
            raise LoaderError(
                f"{source_ref} exceeds batch_bytes={self.limits.max_bytes}"
            )
        if self.rows and (
            len(self.rows) >= self.limits.max_rows
            or self.source_bytes + source_bytes > self.limits.max_bytes
        ):
            yield from self._flush()
        self.rows.append(_LoadedRow(source_ref, source_order, value, source_bytes))
        self.source_bytes += source_bytes

    def finish(self) -> Iterator[ProfileInputBatch]:
        yield from self._flush()

    def _flush(self) -> Iterator[ProfileInputBatch]:
        if not self.rows:
            return
        rows, self.rows = self.rows, []
        self.source_bytes = 0
        yield from self._bounded_batches(rows)

    def _bounded_batches(
        self, rows: list[_LoadedRow]
    ) -> Iterator[ProfileInputBatch]:
        records = source_record_batch([item.value for item in rows])
        if _within_limits(records, self.limits):
            yield self._input_batch(rows, records)
            return
        if len(rows) == 1:
            raise LoaderError(f"{rows[0].source_ref} exceeds Arrow batch limits")
        midpoint = len(rows) // 2
        yield from self._bounded_batches(rows[:midpoint])
        yield from self._bounded_batches(rows[midpoint:])

    def _input_batch(
        self, rows: list[_LoadedRow], records
    ) -> ProfileInputBatch:
        return ProfileInputBatch(
            records,
            ProfileBatchContext(
                tuple(row.source_ref for row in rows),
                tuple(row.source_order for row in rows),
                sum(row.source_bytes for row in rows),
                self.limits,
            ),
        )


class DatasetLoader:
    """Fixed local file loader backed by DuckDB and PyArrow.

    It deliberately has no catalog, entry point, or per-format implementation slot.  Source
    format is inferred from one unambiguous suffix and every result is yielded as a bounded
    host-owned Arrow input batch.
    """

    name = "duckdb-pyarrow"
    version = "1"
    _SUPPORTED = frozenset(_FORMAT_SUFFIXES.values())

    def __init__(
        self,
        *,
        memory_bytes: int = 128 * 1024 * 1024,
        format: str | None = None,
    ) -> None:
        if memory_bytes <= 0:
            raise ValueError("dataset loader memory budget must be positive")
        if format is not None and format not in _FORMAT_SUFFIXES:
            raise ValueError(f"unsupported dataset format: {format!r}")
        self.memory_bytes = memory_bytes
        self.format = format
        self.last_plan: DatasetLoadingPlan | None = None
        self.last_acquired: DatasetProvenance | None = None

    def load(self, source: str | Path) -> Iterator[ProfileInputBatch]:
        source_text = str(source)
        path = Path(source_text).expanduser().resolve()
        if not path.exists() and (
            "/" in source_text or source_text.startswith(("hf:", "huggingface:", "modelscope:"))
        ):
            if self.format is not None:
                raise LoaderError("dataset.format applies only to local dataset sources")
            yield from self._load_remote(source_text)
            return
        if not path.exists():
            raise LoaderError(f"dataset source does not exist: {path}")
        format_name, file_count = self._resolve_local_format(path)
        snapshot = self._local_snapshot(path, format_name)
        self.last_acquired = DatasetProvenance("local", str(path), integrity=snapshot)
        plan = _derive_loading_plan(self.memory_bytes, format_name, file_count)
        self.last_plan = plan
        files = self._local_files(path, format_name)
        if format_name == "xlsx":
            yield from self._load_xlsx(files, plan)
            self._verify_local_snapshot(path, format_name, snapshot)
            return
        if format_name == "arrow":
            yield from self._load_arrow(files, plan)
            self._verify_local_snapshot(path, format_name, snapshot)
            return
        try:
            import duckdb
        except ImportError as error:
            raise LoaderError("Dataset Loading requires duckdb") from error
        connection = duckdb.connect()
        connection.execute(f"SET memory_limit='{self.memory_bytes}B'")
        connection.execute(f"SET threads={plan.file_concurrency}")
        connection.execute("SET preserve_insertion_order=true")
        connection.execute("SET enable_progress_bar=false")
        try:
            source_order = [0]
            window = []
            for file in files:
                window.append(file)
                if len(window) >= plan.file_window:
                    yield from self._scan_window(
                        connection, path, window, format_name, source_order, plan
                    )
                    window.clear()
            if window:
                yield from self._scan_window(
                    connection, path, window, format_name, source_order, plan
                )
        except LoaderError:
            raise
        except Exception as error:
            raise LoaderError(f"failed to scan dataset source {path}: {type(error).__name__}") from error
        finally:
            connection.close()
        self._verify_local_snapshot(path, format_name, snapshot)

    def _resolve_local_format(self, path: Path) -> tuple[str, int]:
        if path.is_file():
            suffix = path.suffix.lower()
            if self.format is not None:
                expected = _FORMAT_SUFFIXES[self.format]
                if suffix in self._SUPPORTED and suffix != expected:
                    raise LoaderError(
                        f"configured dataset format {self.format!r} does not match {path.name!r}"
                    )
                return self.format, 1
            if suffix not in self._SUPPORTED:
                raise LoaderError(f"cannot infer a supported dataset format from {path}")
            return suffix.removeprefix("."), 1

        suffix_counts: dict[str, int] = {}
        for file in self._supported_files(path):
            suffix = file.suffix.lower()
            suffix_counts[suffix] = suffix_counts.get(suffix, 0) + 1
        if self.format is not None:
            suffix = _FORMAT_SUFFIXES[self.format]
            file_count = suffix_counts.get(suffix, 0)
            if file_count == 0:
                raise LoaderError(
                    f"dataset source contains no {self.format} files: {path}"
                )
            return self.format, file_count
        if not suffix_counts:
            raise LoaderError(f"dataset source contains no supported files: {path}")
        if len(suffix_counts) > 1:
            formats = ", ".join(sorted(item.removeprefix(".") for item in suffix_counts))
            raise LoaderError(
                f"dataset source contains multiple formats ({formats}); configure dataset.format"
            )
        suffix, file_count = next(iter(suffix_counts.items()))
        return suffix.removeprefix("."), file_count

    def _supported_files(self, path: Path) -> Iterator[Path]:
        for item in iter_disk_sorted_files(
            path, recursive=True, suffixes=set(self._SUPPORTED)
        ):
            if not any(part.startswith(".") for part in item.relative_to(path).parts):
                yield item

    def _local_files(self, path: Path, format_name: str) -> Iterator[Path]:
        if path.is_file():
            yield path
            return
        suffix = _FORMAT_SUFFIXES[format_name]
        for item in self._supported_files(path):
            if item.suffix.lower() == suffix:
                yield item

    def _local_snapshot(self, path: Path, format_name: str) -> dict[str, str]:
        digest = hashlib.sha256()
        file_count = 0
        size_bytes = 0
        if path.is_file():
            files = iter((path,))
        elif self.format is None:
            files = self._supported_files(path)
        else:
            files = self._local_files(path, format_name)
        for item in files:
            facts = item.stat()
            relative = item.name if path.is_file() else item.relative_to(path).as_posix()
            digest.update(
                f"{relative}\0{facts.st_size}\0{facts.st_mtime_ns}\n".encode("utf-8")
            )
            file_count += 1
            size_bytes += facts.st_size
        return {
            "file_count": str(file_count),
            "size_bytes": str(size_bytes),
            "metadata_sha256": digest.hexdigest(),
        }

    def _verify_local_snapshot(
        self, path: Path, format_name: str, expected: Mapping[str, str]
    ) -> None:
        if self._local_snapshot(path, format_name) != expected:
            raise LoaderError(f"dataset source changed during loading: {path}")

    def _scan_window(self, connection, root, files, format_name, source_order, plan):
        values = [str(item) for item in files]
        if format_name == "parquet":
            relation = connection.execute(
                "SELECT * FROM read_parquet(?, filename=true, union_by_name=true)",
                (values,),
            )
        elif format_name in {"json", "jsonl"}:
            json_format = "newline_delimited" if format_name == "jsonl" else "auto"
            relation = connection.execute(
                "SELECT filename, json FROM read_json_objects(?, format=?, filename=true)",
                (values, json_format),
            )
        elif format_name == "csv":
            relation = connection.execute(
                "SELECT * FROM read_csv(?, header=true, auto_detect=true, "
                "filename=true, union_by_name=true)",
                (values,),
            )
        else:
            raise LoaderError("unsupported physical dataset format")
        limits = _profile_limits(plan)
        builder = _InputBatchBuilder(limits)
        for arrow_batch in relation.to_arrow_reader(plan.batch_rows):
            for row_index in range(arrow_batch.num_rows):
                row = {
                    name: arrow_batch.column(name)[row_index].as_py()
                    for name in arrow_batch.schema.names
                }
                filename = row.pop("filename", None)
                if format_name in {"json", "jsonl"}:
                    raw = row.pop("json")
                    try:
                        value = json.loads(raw)
                    except (TypeError, json.JSONDecodeError) as error:
                        raise LoaderError(f"failed to decode JSON row {source_order[0]}") from error
                else:
                    value = row
                yield from builder.add(
                    f"{filename or root}:row-{source_order[0] + 1}",
                    source_order[0],
                    value,
                )
                source_order[0] += 1
        yield from builder.finish()

    def _load_xlsx(self, files, plan: DatasetLoadingPlan) -> Iterator[ProfileInputBatch]:
        source_order = 0
        builder = _InputBatchBuilder(_profile_limits(plan))
        for source_ref, value in self._ordered_file_rows(
            files, plan, self._read_xlsx_file
        ):
            yield from builder.add(source_ref, source_order, value)
            source_order += 1
        yield from builder.finish()

    def _load_arrow(self, files, plan: DatasetLoadingPlan) -> Iterator[ProfileInputBatch]:
        source_order = 0
        builder = _InputBatchBuilder(_profile_limits(plan))
        def reader(path):
            return self._read_arrow_file(path, plan)

        for source_ref, value in self._ordered_file_rows(files, plan, reader):
            yield from builder.add(source_ref, source_order, value)
            source_order += 1
        yield from builder.finish()

    @staticmethod
    def _read_xlsx_file(path: Path) -> Iterator[tuple[str, Mapping[str, object]]]:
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

    @staticmethod
    def _read_arrow_file(
        path: Path, plan: DatasetLoadingPlan
    ) -> Iterator[tuple[str, Mapping[str, object]]]:
        try:
            import pyarrow as arrow
            import pyarrow.ipc as ipc
        except ImportError as error:
            raise LoaderError("Arrow loading requires pyarrow") from error
        file_order = 0
        with arrow.memory_map(str(path), "r") as stream:
            try:
                reader = ipc.open_stream(stream)
                batches = iter(reader)
            except arrow.ArrowInvalid:
                stream.seek(0)
                reader = ipc.open_file(stream)
                batches = (
                    reader.get_batch(index) for index in range(reader.num_record_batches)
                )
            for arrow_batch in batches:
                for row_index in range(arrow_batch.num_rows):
                    if arrow_batch.slice(row_index, 1).nbytes > plan.batch_bytes:
                        raise LoaderError(
                            f"{path}:row-{file_order + 1} exceeds "
                            f"batch_bytes={plan.batch_bytes}"
                        )
                    value = {
                        name: arrow_batch.column(name)[row_index].as_py()
                        for name in arrow_batch.schema.names
                    }
                    yield f"{path}:row-{file_order + 1}", value
                    file_order += 1

    def _ordered_file_rows(self, files, plan, reader):
        window = []
        for path in files:
            window.append(path)
            if len(window) >= plan.file_window:
                yield from self._ordered_window_rows(window, plan.file_concurrency, reader)
                window.clear()
        if window:
            yield from self._ordered_window_rows(window, plan.file_concurrency, reader)

    @staticmethod
    def _ordered_window_rows(files, concurrency, reader):
        if concurrency == 1:
            for path in files:
                yield from reader(path)
            return
        stopped = threading.Event()
        outputs = [queue.Queue(maxsize=1) for _ in files]

        def publish(path, output):
            try:
                for item in reader(path):
                    if not _queue_put(output, item, stopped):
                        return
            except BaseException as error:
                _queue_put(output, _WorkerFailure(error), stopped)
            finally:
                _queue_put(output, _END_OF_FILE, stopped)

        executor = ThreadPoolExecutor(max_workers=concurrency)
        futures = [
            executor.submit(publish, path, output)
            for path, output in zip(files, outputs)
        ]
        try:
            for output in outputs:
                while True:
                    item = output.get()
                    if item is _END_OF_FILE:
                        break
                    if isinstance(item, _WorkerFailure):
                        raise item.error
                    yield item
        finally:
            stopped.set()
            for future in futures:
                future.cancel()
            executor.shutdown(wait=True, cancel_futures=True)

    def _load_remote(self, locator: str) -> Iterator[ProfileInputBatch]:
        provider, repository, revision = _parse_remote_locator(locator)
        plan = _derive_loading_plan(self.memory_bytes, "provider", 1)
        self.last_plan = plan
        try:
            from datasets import load_dataset
        except ImportError:
            load_dataset = None
        if provider in {None, "huggingface"}:
            if load_dataset is None:
                if provider == "huggingface":
                    raise LoaderError(
                        f"explicit HuggingFace dataset locator {locator!r} is unavailable"
                    )
            else:
                try:
                    rows = load_dataset(
                        repository,
                        revision=revision,
                        split="train",
                        streaming=True,
                    )
                except Exception as error:
                    if provider == "huggingface" or not _allows_provider_advance(error):
                        raise LoaderError(
                            f"failed to acquire explicit HuggingFace dataset locator {locator!r}"
                        ) from error
                else:
                    provenance = DatasetProvenance(
                        "huggingface",
                        repository,
                        resolved_revision=revision,
                        integrity={"revision": revision},
                    )
                    self.last_acquired = provenance
                    yield from self._rows_to_batches(rows, provenance, plan)
                    return
        try:
            from modelscope.msdatasets import MsDataset
        except ImportError as error:
            raise LoaderError(
                f"dataset locator {locator!r} is unavailable through the fixed HuggingFace/ModelScope chain"
            ) from error
        try:
            rows = MsDataset.load(
                repository,
                revision=revision,
                use_streaming=True,
            )
        except Exception as error:
            raise LoaderError(f"failed to acquire dataset locator {locator!r}") from error
        provenance = DatasetProvenance(
            "modelscope",
            repository,
            resolved_revision=revision,
            integrity={"revision": revision},
        )
        self.last_acquired = provenance
        yield from self._rows_to_batches(rows, provenance, plan)

    def _rows_to_batches(
        self, rows, provenance: DatasetProvenance, plan: DatasetLoadingPlan
    ) -> Iterator[ProfileInputBatch]:
        source_prefix = f"{provenance.provider}://{provenance.locator}"
        builder = _InputBatchBuilder(_profile_limits(plan))
        if hasattr(rows, "with_format"):
            # Provider batch APIs are row-count bounded and may materialize an
            # arbitrarily wide batch before the host can enforce its byte limit.
            rows = rows.with_format("arrow")
        source_order = 0
        for row in rows:
            arrow_batches = None
            if hasattr(row, "to_batches"):
                arrow_batches = row.to_batches()
            elif hasattr(row, "schema") and hasattr(row, "num_rows"):
                arrow_batches = (row,)
            if arrow_batches is not None:
                for arrow_batch in arrow_batches:
                    for index in range(arrow_batch.num_rows):
                        value = {
                            name: arrow_batch.column(name)[index].as_py()
                            for name in arrow_batch.schema.names
                        }
                        yield from builder.add(
                            f"{source_prefix}#row-{source_order + 1}", source_order, value
                        )
                        source_order += 1
                continue
            if hasattr(row, "as_py"):
                row = row.as_py()
            if not isinstance(row, Mapping):
                try:
                    row = dict(row)
                except (TypeError, ValueError) as error:
                    raise LoaderError(f"provider row {source_order} is not an object") from error
            yield from builder.add(
                f"{source_prefix}#row-{source_order + 1}", source_order, row
            )
            source_order += 1
        yield from builder.finish()


def _derive_loading_plan(
    memory_bytes: int, format_name: str, file_count: int
) -> DatasetLoadingPlan:
    if file_count <= 0:
        raise ValueError("dataset loading requires at least one file")
    batch_bytes = max(1, min(4 * 1024 * 1024, memory_bytes // 16))
    batch_rows = max(
        1,
        min(8192, batch_bytes // _ROW_BYTE_ESTIMATES[format_name]),
    )
    cpu_count = max(1, os.cpu_count() or 1)
    memory_concurrency = max(
        1, memory_bytes // (2 * _WORKER_MEMORY_BYTES[format_name])
    )
    file_concurrency = min(file_count, cpu_count, 8, memory_concurrency)
    if format_name in _SERIAL_FORMATS:
        file_concurrency = 1
    memory_window = max(1, memory_bytes // _FILE_WINDOW_BYTES[format_name])
    file_window = min(file_count, memory_window, max(1, file_concurrency * 2))
    return DatasetLoadingPlan(
        format_name,
        memory_bytes,
        batch_rows,
        batch_bytes,
        file_count,
        file_window,
        file_concurrency,
        1,
    )


def _profile_limits(plan: DatasetLoadingPlan) -> ProfileBatchLimits:
    return ProfileBatchLimits(plan.batch_rows, plan.batch_bytes, plan.memory_bytes)


def _queue_put(output, item, stopped: threading.Event) -> bool:
    while not stopped.is_set():
        try:
            output.put(item, timeout=0.05)
            return True
        except queue.Full:
            continue
    return False


def _parse_remote_locator(locator: str) -> tuple[str | None, str, str]:
    provider = None
    value = locator
    for prefix, name in (
        ("huggingface://", "huggingface"),
        ("hf://", "huggingface"),
        ("modelscope://", "modelscope"),
    ):
        if value.startswith(prefix):
            provider = name
            value = value[len(prefix) :]
            break
    repository, separator, revision = value.rpartition("@")
    if not separator or not repository or not revision:
        raise LoaderError(
            "remote dataset locators must pin an immutable revision as "
            "'<provider>://<repository>@<revision>'"
        )
    return provider, repository, revision


def _allows_provider_advance(error: BaseException) -> bool:
    not_found = {"DatasetNotFoundError", "RepositoryNotFoundError"}
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, (ConnectionError, TimeoutError, ImportError)) or any(
            cls.__name__ in not_found for cls in type(current).__mro__
        ):
            return True
        current = current.__cause__ or current.__context__
    return False


def _within_limits(records, limits: ProfileBatchLimits) -> bool:
    return (
        records.nbytes <= limits.max_bytes
        and records.nbytes <= limits.max_memory_bytes
    )


__all__ = [
    "DatasetLoader", "DatasetLoadingPlan", "DatasetProvenance", "LoaderError",
]
