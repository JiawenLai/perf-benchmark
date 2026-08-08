from __future__ import annotations

import csv
import hashlib
import json
import importlib
import ijson
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from importlib.metadata import entry_points
from pathlib import Path
from typing import Annotated, Any, Callable

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

from perf_benchmark.core.resource_locator import (
    ResourceLocationKind,
    ResourceLocatorError,
    locate_resource,
)


LOADER_ENTRY_POINT_GROUP = "perf_benchmark.dataset_loaders"


class LoaderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    batch_rows: Annotated[StrictInt, Field(gt=0)] = 1024
    batch_bytes: Annotated[StrictInt, Field(gt=0)] = 8 * 1024 * 1024
    format: StrictStr | None = None
    subset: Annotated[StrictStr, Field(min_length=1)] | None = None
    split: Annotated[StrictStr, Field(min_length=1)] | None = None


class LoaderErrorKind(str, Enum):
    UNAVAILABLE = "unavailable"
    NOT_FOUND = "not-found"
    TERMINAL = "terminal"


class LoaderError(RuntimeError):
    def __init__(self, message: str, *, kind: LoaderErrorKind = LoaderErrorKind.TERMINAL) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class LoaderCapabilities:
    formats: tuple[str, ...]
    bounded_batches: bool = True
    preserves_physical_values: bool = True
    emits_canonical_records: bool = False


@dataclass(frozen=True, slots=True)
class PhysicalRecord:
    source_ref: str
    source_order: int
    value: object


@dataclass(frozen=True, slots=True)
class PhysicalBatch:
    records: tuple[PhysicalRecord, ...]


@dataclass(frozen=True, slots=True)
class AcquiredDataset:
    provider: str
    resolved_revision: str | None
    batches: Iterable[PhysicalBatch]
    integrity: Mapping[str, object] | None = None


class DatasetLoader:
    """Fixed local file loader backed by DuckDB and PyArrow.

    It deliberately has no catalog, entry point, or per-format implementation slot.  Source
    format is inferred from one unambiguous suffix and every result is yielded as a bounded
    ``PhysicalBatch``.
    """

    name = "duckdb-pyarrow"
    version = "1"
    _SUPPORTED = frozenset({".csv", ".json", ".jsonl", ".parquet", ".arrow"})

    def __init__(self, *, batch_rows: int = 1024, batch_bytes: int = 8 * 1024 * 1024) -> None:
        if batch_rows <= 0 or batch_bytes <= 0:
            raise ValueError("dataset loader batch bounds must be positive")
        self.batch_rows = batch_rows
        self.batch_bytes = batch_bytes

    def load(self, source: str | Path) -> Iterator[PhysicalBatch]:
        try:
            import duckdb
        except ImportError as error:
            raise LoaderError("Dataset Loading requires duckdb") from error
        path = Path(source).expanduser().resolve()
        files = (path,) if path.is_file() else tuple(
            item
            for item in sorted(path.rglob("*"))
            if item.is_file() and item.suffix.lower() in self._SUPPORTED
            and not any(part.startswith(".") for part in item.relative_to(path).parts)
        )
        if not files:
            raise LoaderError(f"dataset source contains no supported files: {path}")
        suffixes = {item.suffix.lower() for item in files}
        if len(suffixes) != 1:
            raise LoaderError(
                "dataset source contains multiple formats; one CSV, JSON, JSONL, Parquet, or Arrow "
                "format is required"
            )
        physical_format = next(iter(suffixes))
        connection = duckdb.connect()
        connection.execute("SET memory_limit='128MB'")
        connection.execute("SET threads=2")
        connection.execute("SET preserve_insertion_order=false")
        try:
            values = [str(item) for item in files]
            if physical_format == ".parquet":
                relation = connection.execute(
                    "SELECT * FROM read_parquet(?, filename=true)", (values,)
                )
            elif physical_format in {".json", ".jsonl"}:
                relation = connection.execute(
                    "SELECT filename, json FROM read_json_objects(?, format='auto', filename=true)",
                    (values,),
                )
            elif physical_format == ".csv":
                relation = connection.execute(
                    "SELECT * FROM read_csv(?, header=true, auto_detect=true, filename=true)",
                    (values,),
                )
            else:
                raise LoaderError("Arrow IPC input is not supported by the fixed DuckDB scanner")
            reader = relation.to_arrow_reader(self.batch_rows)
            source_order = 0
            for arrow_batch in reader:
                buffered: list[PhysicalRecord] = []
                buffered_bytes = 0
                for row_index in range(arrow_batch.num_rows):
                    row = {
                        name: arrow_batch.column(name)[row_index].as_py()
                        for name in arrow_batch.schema.names
                    }
                    filename = row.pop("filename", None)
                    if physical_format in {".json", ".jsonl"}:
                        raw = row.pop("json")
                        try:
                            value = json.loads(raw)
                        except (TypeError, json.JSONDecodeError) as error:
                            raise LoaderError(f"failed to decode JSON row {source_order}") from error
                    else:
                        value = row
                    encoded = len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
                    if encoded > self.batch_bytes:
                        raise LoaderError(
                            f"dataset row {source_order} exceeds batch_bytes={self.batch_bytes}"
                        )
                    if buffered and (
                        len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes
                    ):
                        yield PhysicalBatch(tuple(buffered))
                        buffered, buffered_bytes = [], 0
                    source_ref = f"{filename or path}:row-{source_order + 1}"
                    buffered.append(PhysicalRecord(source_ref, source_order, value))
                    buffered_bytes += encoded
                    source_order += 1
                if buffered:
                    yield PhysicalBatch(tuple(buffered))
        except LoaderError:
            raise
        except Exception as error:
            raise LoaderError(f"failed to scan dataset source {path}: {type(error).__name__}") from error
        finally:
            connection.close()


class LoaderResolutionChain:
    """Fixed acquisition chain owned by the Loader implementation."""

    def __init__(self, stages: Iterable[object]) -> None:
        self.stages = tuple(stages)
        if not self.stages:
            raise ValueError("Loader resolution chain must not be empty")
        self.last_acquired: AcquiredDataset | None = None
        self.attempts: tuple[Mapping[str, str], ...] = ()

    @classmethod
    def default(
        cls,
        *,
        batch_rows: int = 1024,
        batch_bytes: int = 8 * 1024 * 1024,
        selected_format: str | None = None,
        subset: str | None = None,
        split: str | None = None,
    ) -> "LoaderResolutionChain":
        return cls(
            (
                _LocalProvider(
                    batch_rows=batch_rows,
                    batch_bytes=batch_bytes,
                    selected_format=selected_format,
                ),
                _HuggingFaceProvider(
                    batch_rows=batch_rows,
                    batch_bytes=batch_bytes,
                    subset=subset,
                    split=split,
                ),
                _ModelScopeProvider(batch_rows=batch_rows, batch_bytes=batch_bytes),
            )
        )

    def acquire(self, locator: str | Path) -> AcquiredDataset:
        failures: list[str] = []
        attempts: list[Mapping[str, str]] = []
        for stage in self.stages:
            try:
                acquired = stage.acquire(str(locator))
            except LoaderError as error:
                if error.kind not in {LoaderErrorKind.UNAVAILABLE, LoaderErrorKind.NOT_FOUND}:
                    raise
                failures.append(f"{stage.name}: {error.kind.value}")
                attempts.append({"provider": stage.name, "code": error.kind.value})
                continue
            self.last_acquired = acquired
            self.attempts = tuple(attempts)
            return acquired
        self.attempts = tuple(attempts)
        raise LoaderError(
            f"dataset resource was not found by the fixed provider chain ({'; '.join(failures)})",
            kind=LoaderErrorKind.TERMINAL,
        )

    def load(self, locator: str | Path) -> Iterator[PhysicalBatch]:
        yield from self.acquire(locator).batches


class _LocalProvider:
    name = "local"

    def __init__(
        self,
        *,
        batch_rows: int,
        batch_bytes: int,
        selected_format: str | None,
    ) -> None:
        self.loader = LocalJsonLoader(
            batch_rows=batch_rows,
            batch_bytes=batch_bytes,
            selected_format=selected_format,
        )

    def acquire(self, locator: str) -> AcquiredDataset:
        try:
            located = locate_resource(locator, resource_kind="dataset")
        except ResourceLocatorError as error:
            raise LoaderError(str(error), kind=LoaderErrorKind.TERMINAL) from error
        if located.kind is ResourceLocationKind.HUB:
            raise LoaderError("resource is not local", kind=LoaderErrorKind.NOT_FOUND)
        assert located.path is not None
        return self.loader.acquire(located.path)


class _HuggingFaceProvider:
    name = "huggingface"

    def __init__(
        self,
        *,
        batch_rows: int,
        batch_bytes: int,
        subset: str | None,
        split: str | None,
    ) -> None:
        self.batch_rows = batch_rows
        self.batch_bytes = batch_bytes
        self.subset = subset
        self.split = split

    def acquire(self, locator: str) -> AcquiredDataset:
        try:
            datasets = importlib.import_module("datasets")
            hub = importlib.import_module("huggingface_hub")
        except (ImportError, ModuleNotFoundError) as error:
            raise LoaderError(
                "HuggingFace dataset SDK is unavailable", kind=LoaderErrorKind.UNAVAILABLE
            ) from error
        try:
            metadata = hub.HfApi().dataset_info(repo_id=locator, revision=None)
            revision = str(getattr(metadata, "sha", "") or "")
            if not revision:
                raise LoaderError("HuggingFace did not provide a resolved revision")
            subsets = tuple(datasets.get_dataset_config_names(locator, revision=revision))
            if self.subset is None and len(subsets) != 1:
                raise LoaderError(
                    f"HuggingFace dataset requires one explicit subset; available: {', '.join(subsets)}"
                )
            subset = self.subset or subsets[0]
            if subset not in subsets:
                raise LoaderError(
                    f"HuggingFace dataset subset {subset!r} is unavailable; "
                    f"available: {', '.join(subsets)}"
                )
            splits = tuple(
                datasets.get_dataset_split_names(locator, subset, revision=revision)
            )
            if self.split is None and len(splits) != 1:
                raise LoaderError(
                    f"HuggingFace dataset requires one explicit split; available: {', '.join(splits)}"
                )
            split = self.split or splits[0]
            if split not in splits:
                raise LoaderError(
                    f"HuggingFace dataset split {split!r} is unavailable; "
                    f"available: {', '.join(splits)}"
                )
            rows = datasets.load_dataset(
                locator,
                subset,
                split=split,
                revision=revision,
                streaming=True,
            )
        except LoaderError:
            raise
        except Exception as error:
            raise LoaderError(
                f"HuggingFace acquisition failed for {locator}: {type(error).__name__}",
                kind=_provider_error_kind(error),
            ) from error
        return AcquiredDataset(
            "huggingface",
            revision,
            _rows_to_batches(
                rows,
                source_prefix=f"huggingface://{locator}@{revision}",
                batch_rows=self.batch_rows,
                batch_bytes=self.batch_bytes,
            ),
            integrity={
                "resolved_revision": revision,
                "subset": subset,
                "split": split,
            },
        )


class _ModelScopeProvider:
    name = "modelscope"

    def __init__(self, *, batch_rows: int, batch_bytes: int) -> None:
        self.batch_rows = batch_rows
        self.batch_bytes = batch_bytes

    def acquire(self, locator: str) -> AcquiredDataset:
        try:
            importlib.import_module("modelscope")
            api_module = importlib.import_module("modelscope.hub.api")
            dataset_module = importlib.import_module("modelscope.msdatasets")
        except (ImportError, ModuleNotFoundError) as error:
            raise LoaderError(
                "ModelScope dataset SDK is unavailable", kind=LoaderErrorKind.UNAVAILABLE
            ) from error
        try:
            metadata = api_module.HubApi().get_dataset_info(locator, revision=None)
            revision = _metadata_revision(metadata)
            if not revision:
                raise LoaderError("ModelScope did not provide a resolved revision")
            rows = dataset_module.MsDataset.load(
                locator, version=revision, use_streaming=True
            )
        except LoaderError:
            raise
        except Exception as error:
            raise LoaderError(
                f"ModelScope acquisition failed for {locator}: {type(error).__name__}",
                kind=_provider_error_kind(error),
            ) from error
        return AcquiredDataset(
            "modelscope",
            revision,
            _rows_to_batches(
                rows,
                source_prefix=f"modelscope://{locator}@{revision}",
                batch_rows=self.batch_rows,
                batch_bytes=self.batch_bytes,
            ),
            integrity={"resolved_revision": revision},
        )


class LocalJsonLoader:
    _SUPPORTED_SUFFIXES = {".json", ".jsonl", ".csv", ".xlsx", ".parquet", ".arrow"}

    def __init__(
        self,
        *,
        batch_rows: int = 1024,
        batch_bytes: int = 8 * 1024 * 1024,
        selected_format: str | None = None,
    ) -> None:
        if batch_rows <= 0 or batch_bytes <= 0:
            raise ValueError("loader batch bounds must be positive")
        if selected_format is not None:
            selected_format = selected_format.lower().lstrip(".")
            if f".{selected_format}" not in self._SUPPORTED_SUFFIXES:
                raise ValueError(f"unsupported local dataset format: {selected_format!r}")
        self.batch_rows = batch_rows
        self.batch_bytes = batch_bytes
        self.selected_format = selected_format

    def acquire(self, source: str | Path) -> AcquiredDataset:
        path = Path(source).expanduser().resolve()
        if not path.exists():
            raise LoaderError(f"local dataset source does not exist: {path}")
        if _is_huggingface_saved_dataset(path):
            return self._acquire_saved_dataset(path)
        if _is_hub_snapshot(path):
            acquired = self._acquire_hub_snapshot(path)
            if acquired is not None:
                return acquired
        files = self._selection_files(path)
        acquired = self._acquire_standard_sdk(files)
        if acquired is not None:
            return acquired
        physical_format = self._physical_format(files)
        return AcquiredDataset(
            "local",
            None,
            self._load_files(files, physical_format),
            integrity={
                "layout": "standard-files",
                "format": physical_format,
                "loader": physical_format,
                "artifact_identity": _files_identity(files),
            },
        )

    def load(self, source: str | Path) -> Iterator[PhysicalBatch]:
        yield from self.acquire(source).batches

    def _selection_files(self, path: Path) -> tuple[Path, ...]:
        if path.is_file():
            files = (path,)
        else:
            files = tuple(
                sorted(
                    item
                    for item in path.rglob("*")
                    if item.is_file()
                    and item.suffix.lower() in self._SUPPORTED_SUFFIXES
                    and not any(
                        part.startswith(".") for part in item.relative_to(path).parts
                    )
                )
            )
        if self.selected_format is not None:
            suffix = f".{self.selected_format}"
            files = tuple(item for item in files if item.suffix.lower() == suffix)
        if not files:
            raise LoaderError(f"local dataset source contains no supported files: {path}")
        self._physical_format(files)
        return files

    def _physical_format(self, files: tuple[Path, ...]) -> str:
        suffixes = {item.suffix.lower() for item in files}
        if len(suffixes) != 1:
            formats = ", ".join(sorted(item.lstrip(".") for item in suffixes))
            raise LoaderError(
                "local dataset source contains multiple dataset formats; "
                f"set loader_settings.format explicitly ({formats})"
            )
        return next(iter(suffixes)).lstrip(".")

    def _load_files(
        self, files: tuple[Path, ...], physical_format: str
    ) -> Iterator[PhysicalBatch]:
        source_order = 0
        buffered: list[PhysicalRecord] = []
        buffered_bytes = 0
        for file in files:
            records = self._format_records(file, physical_format)
            for record in records:
                encoded = self._record_size(record)
                if buffered and (len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes):
                    yield PhysicalBatch(tuple(buffered))
                    buffered, buffered_bytes = [], 0
                buffered.append(PhysicalRecord(record.source_ref, source_order, record.value))
                source_order += 1
                buffered_bytes += encoded
        if buffered:
            yield PhysicalBatch(tuple(buffered))

    def _format_records(
        self, path: Path, physical_format: str
    ) -> Iterator[PhysicalRecord]:
        if physical_format in {"json", "jsonl"}:
            yield from self._records(path)
            return
        if physical_format == "csv":
            yield from self._csv_records(path)
            return
        if physical_format == "xlsx":
            yield from self._xlsx_records(path)
            return
        yield from self._arrow_records(path, physical_format)

    def _csv_records(self, path: Path) -> Iterator[PhysicalRecord]:
        try:
            with path.open("r", encoding="utf-8", newline="") as stream:
                for index, value in enumerate(csv.DictReader(stream)):
                    yield PhysicalRecord(f"{path}:row-{index + 2}", index, dict(value))
        except (OSError, UnicodeError, csv.Error) as error:
            raise LoaderError(f"failed to read CSV dataset {path}: {error}") from error

    def _xlsx_records(self, path: Path) -> Iterator[PhysicalRecord]:
        try:
            import openpyxl
        except ImportError as error:
            raise LoaderError("XLSX loading requires openpyxl") from error
        try:
            workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
            try:
                sheet = workbook.active
                rows = sheet.iter_rows(values_only=True)
                headers = tuple(str(value) for value in next(rows))
                for index, values in enumerate(rows):
                    yield PhysicalRecord(
                        f"{path}:row-{index + 2}",
                        index,
                        dict(zip(headers, values)),
                    )
            finally:
                workbook.close()
        except (OSError, StopIteration, ValueError) as error:
            raise LoaderError(f"failed to read XLSX dataset {path}: {error}") from error

    def _arrow_records(
        self, path: Path, physical_format: str
    ) -> Iterator[PhysicalRecord]:
        try:
            import pyarrow as pa
            import pyarrow.ipc as ipc
            import pyarrow.parquet as parquet
        except ImportError as error:
            raise LoaderError(f"{physical_format} loading requires pyarrow") from error
        try:
            if physical_format == "parquet":
                batches = parquet.ParquetFile(path).iter_batches(batch_size=self.batch_rows)
                source = None
            else:
                source = pa.memory_map(str(path), "r")
                reader = ipc.open_file(source)
                batches = (
                    reader.get_batch(index) for index in range(reader.num_record_batches)
                )
            try:
                index = 0
                for batch in batches:
                    for value in batch.to_pylist():
                        yield PhysicalRecord(f"{path}:row-{index + 1}", index, value)
                        index += 1
            finally:
                if source is not None:
                    source.close()
        except (OSError, ValueError, pa.ArrowException) as error:
            raise LoaderError(f"failed to read {physical_format} dataset {path}: {error}") from error

    def _acquire_saved_dataset(self, path: Path) -> AcquiredDataset:
        try:
            datasets = importlib.import_module("datasets")
            load_from_disk = getattr(datasets, "load_from_disk")
        except (ImportError, ModuleNotFoundError, AttributeError) as error:
            raise LoaderError(
                "recognized HuggingFace save_to_disk layout requires the datasets package"
            ) from error
        try:
            rows = _sdk_rows(load_from_disk(str(path), keep_in_memory=False))
        except Exception as error:
            raise LoaderError(
                f"failed to load recognized HuggingFace save_to_disk layout: {path}"
            ) from error
        return AcquiredDataset(
            "local",
            None,
            _rows_to_batches(
                rows,
                source_prefix=f"huggingface-local://{path.name}",
                batch_rows=self.batch_rows,
                batch_bytes=self.batch_bytes,
            ),
            integrity={
                "layout": "save-to-disk",
                "sdk": "datasets",
                "sdk_version": str(getattr(datasets, "__version__", "unknown")),
                "artifact_identity": _files_identity(tuple(sorted(path.rglob("*")))),
            },
        )

    def _acquire_hub_snapshot(self, path: Path) -> AcquiredDataset | None:
        try:
            datasets = importlib.import_module("datasets")
            rows = _sdk_rows(datasets.load_dataset(str(path), streaming=True))
        except (ImportError, ModuleNotFoundError, AttributeError, OSError, RuntimeError, TypeError, ValueError):
            pass
        else:
            return AcquiredDataset(
                "huggingface",
                None,
                _rows_to_batches(
                    rows,
                    source_prefix=f"huggingface-local://{path.name}",
                    batch_rows=self.batch_rows,
                    batch_bytes=self.batch_bytes,
                ),
                integrity={"layout": "hub-snapshot", "artifact_identity": _directory_identity(path)},
            )
        try:
            importlib.import_module("modelscope")
            module = importlib.import_module("modelscope.msdatasets")
            rows = _sdk_rows(module.MsDataset.load(str(path), use_streaming=True))
        except (ImportError, ModuleNotFoundError, AttributeError, OSError, RuntimeError, TypeError, ValueError):
            return None
        return AcquiredDataset(
            "modelscope",
            None,
            _rows_to_batches(
                rows,
                source_prefix=f"modelscope-local://{path.name}",
                batch_rows=self.batch_rows,
                batch_bytes=self.batch_bytes,
            ),
            integrity={"layout": "hub-snapshot", "artifact_identity": _directory_identity(path)},
        )

    def _acquire_standard_sdk(
        self, files: tuple[Path, ...]
    ) -> AcquiredDataset | None:
        physical_format = self._physical_format(files)
        builder = {
            "json": "json",
            "jsonl": "json",
            "csv": "csv",
            "parquet": "parquet",
            "arrow": "arrow",
        }.get(physical_format)
        if builder is not None:
            try:
                datasets = importlib.import_module("datasets")
                rows = _sdk_rows(
                    datasets.load_dataset(
                        builder,
                        data_files=[str(item.resolve()) for item in files],
                        streaming=True,
                    )
                )
            except (ImportError, ModuleNotFoundError, AttributeError, OSError, RuntimeError, TypeError, ValueError):
                pass
            else:
                return AcquiredDataset(
                    "huggingface",
                    None,
                    _rows_to_batches(
                        rows,
                        source_prefix=f"huggingface-local://{_files_identity(files)}",
                        batch_rows=self.batch_rows,
                        batch_bytes=self.batch_bytes,
                    ),
                    integrity={
                        "layout": "standard-files",
                        "format": physical_format,
                        "loader": builder,
                        "artifact_identity": _files_identity(files),
                    },
                )
        return None

    def _load_jsonl(self, path: Path) -> Iterator[PhysicalBatch]:
        yield from self._batch(self._records(path))

    def _load_json(self, path: Path) -> Iterator[PhysicalBatch]:
        yield from self._batch(self._json_records(path))

    def _json_records(self, path: Path) -> Iterator[PhysicalRecord]:
        try:
            with path.open("rb") as stream:
                first = b""
                while not first or first.isspace():
                    first = stream.read(1)
                    if not first:
                        raise LoaderError(f"JSON source is empty: {path}")
                stream.seek(0)
                if first == b"[":
                    for index, item in enumerate(ijson.items(stream, "item")):
                        record = PhysicalRecord(f"{path}:$[{index}]", index, item)
                        self._record_size(record)
                        yield record
                    return
                if first == b"{":
                    if path.stat().st_size > self.batch_bytes:
                        raise LoaderError(
                            f"{path}: JSON object exceeds loader batch_bytes={self.batch_bytes}"
                        )
                    value = next(ijson.items(stream, ""))
                    if not isinstance(value, Mapping):
                        raise LoaderError(f"JSON source must contain an object or array: {path}")
                    yield PhysicalRecord(f"{path}:$", 0, value)
                    return
                raise LoaderError(f"JSON source must contain an object or array: {path}")
        except LoaderError:
            raise
        except (OSError, UnicodeError, ijson.JSONError, StopIteration) as error:
            raise LoaderError(f"failed to decode {path}: {error}") from error

    def _records(self, path: Path) -> Iterator[PhysicalRecord]:
        if path.suffix.lower() == ".json":
            yield from self._json_records(path)
            return
        try:
            with path.open("rb") as stream:
                line_number = 0
                while line := stream.readline(self.batch_bytes + 2):
                    line_number += 1
                    if len(line) > self.batch_bytes + 1 or (
                        len(line) == self.batch_bytes + 1 and not line.endswith(b"\n")
                    ):
                        raise LoaderError(
                            f"{path} line {line_number} exceeds loader batch_bytes={self.batch_bytes}"
                        )
                    if not line.strip():
                        continue
                    try:
                        value = json.loads(line.decode("utf-8"))
                    except (UnicodeError, json.JSONDecodeError) as error:
                        raise LoaderError(
                            f"failed to decode {path} line {line_number}: {error}"
                        ) from error
                    record = PhysicalRecord(f"{path}:{line_number}", line_number - 1, value)
                    self._record_size(record)
                    yield record
        except LoaderError:
            raise
        except (OSError, UnicodeError) as error:
            raise LoaderError(f"failed to read {path}: {error}") from error

    def _batch(self, records: Iterable[PhysicalRecord]) -> Iterator[PhysicalBatch]:
        buffered: list[PhysicalRecord] = []
        buffered_bytes = 0
        for record in records:
            encoded = self._record_size(record)
            if buffered and (len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes):
                yield PhysicalBatch(tuple(buffered))
                buffered, buffered_bytes = [], 0
            buffered.append(record)
            buffered_bytes += encoded
        if buffered:
            yield PhysicalBatch(tuple(buffered))

    def _record_size(self, record: PhysicalRecord) -> int:
        encoded = len(json.dumps(record.value, ensure_ascii=False).encode("utf-8"))
        if encoded > self.batch_bytes:
            raise LoaderError(
                f"{record.source_ref}: record exceeds loader batch_bytes={self.batch_bytes}"
            )
        return encoded


@dataclass(frozen=True, slots=True)
class LoaderDefinition:
    name: str
    version: str
    capabilities: LoaderCapabilities
    factory: Callable[[Mapping[str, Any]], Any]
    applicable: Callable[[str], bool]
    settings_model: type[BaseModel]
    origin: str = "builtin"

    def __post_init__(self) -> None:
        if not self.name or not self.version:
            raise ValueError("loader identity must not be empty")

    def validate_settings(self, values: Mapping[str, Any]) -> Mapping[str, Any]:
        return self.settings_model.model_validate(dict(values)).model_dump(mode="python")

    def create(self, values: Mapping[str, Any]) -> Any:
        return self.factory(self.validate_settings(values))


class LoaderCatalog:
    def __init__(self, definitions: Iterable[LoaderDefinition]) -> None:
        values = tuple(definitions)
        names = [item.name for item in values]
        if len(names) != len(set(names)):
            raise ValueError("duplicate dataset loader definition")
        self._definitions = {item.name: item for item in values}

    @classmethod
    def discover(cls) -> "LoaderCatalog":
        definitions = list(built_in_loader_definitions())
        discovered = entry_points()
        if hasattr(discovered, "select"):
            points = discovered.select(group=LOADER_ENTRY_POINT_GROUP)
        elif isinstance(discovered, Mapping):
            points = discovered.get(LOADER_ENTRY_POINT_GROUP, ())
        else:
            points = ()
        for point in points:
            loaded = point.load()
            definition = loaded() if callable(loaded) and not isinstance(loaded, LoaderDefinition) else loaded
            if not isinstance(definition, LoaderDefinition):
                raise TypeError(f"loader entry point {point.name!r} did not return LoaderDefinition")
            definitions.append(
                LoaderDefinition(
                    definition.name, definition.version, definition.capabilities, definition.factory,
                    definition.applicable, definition.settings_model,
                    origin=f"entry-point:{point.name}",
                )
            )
        return cls(definitions)

    def resolve(self, name: str) -> LoaderDefinition:
        try:
            return self._definitions[name]
        except KeyError as error:
            available = ", ".join(sorted(self._definitions)) or "<none>"
            raise ValueError(f"unknown dataset loader {name!r}; available: {available}") from error

    def definitions(self) -> tuple[LoaderDefinition, ...]:
        return tuple(self._definitions.values())

    def detect(self, locator: str) -> LoaderDefinition:
        candidates = tuple(
            definition
            for definition in self._definitions.values()
            if definition.applicable(locator)
        )
        if len(candidates) != 1:
            names = ", ".join(sorted(item.name for item in candidates)) or "none"
            raise ValueError(
                "automatic Loader resolution requires one applicable definition; "
                f"ambiguous candidates: {names}"
            )
        return candidates[0]


def built_in_loader_definitions() -> tuple[LoaderDefinition, ...]:
    return (
        LoaderDefinition(
            name="local-json",
            version="1",
            capabilities=LoaderCapabilities(("json", "jsonl")),
            factory=lambda settings: LoaderResolutionChain.default(
                batch_rows=settings["batch_rows"],
                batch_bytes=settings["batch_bytes"],
                selected_format=settings["format"],
                subset=settings["subset"],
                split=settings["split"],
            ),
            applicable=_local_json_applicable,
            settings_model=LoaderSettings,
        ),
    )


def _local_json_applicable(locator: str) -> bool:
    path = Path(locator).expanduser()
    explicit_local = path.is_absolute() or locator.startswith(("./", "../", "~"))
    if path.exists() or explicit_local:
        return path.is_dir() or path.suffix.lower() in LocalJsonLoader._SUPPORTED_SUFFIXES
    return "/" in locator and path.suffix == ""


def _is_huggingface_saved_dataset(path: Path) -> bool:
    return path.is_dir() and (
        (path / "dataset_dict.json").is_file()
        or ((path / "state.json").is_file() and (path / "dataset_info.json").is_file())
    )


def _is_hub_snapshot(path: Path) -> bool:
    return path.is_dir() and (
        (path / ".gitattributes").is_file() or path.parent.name == "snapshots"
    )


def _sdk_rows(value: object) -> Iterable[object]:
    if isinstance(value, Mapping):
        if len(value) != 1:
            choices = ", ".join(sorted(str(key) for key in value))
            raise ValueError(
                f"local dataset SDK returned multiple splits; select one explicitly: {choices}"
            )
        return next(iter(value.values()))
    return value  # type: ignore[return-value]


def _files_identity(files: tuple[Path, ...]) -> str:
    digest = hashlib.sha256()
    for path in files:
        if not path.is_file():
            continue
        digest.update(str(path.resolve()).encode())
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
    return digest.hexdigest()


def _directory_identity(path: Path) -> str:
    return _files_identity(tuple(sorted(item for item in path.rglob("*") if item.is_file())))


def _rows_to_batches(
    rows: Iterable[object],
    *,
    source_prefix: str,
    batch_rows: int,
    batch_bytes: int,
) -> Iterator[PhysicalBatch]:
    buffered: list[PhysicalRecord] = []
    buffered_bytes = 0
    for source_order, row in enumerate(rows):
        if hasattr(row, "as_py"):
            row = row.as_py()
        if not isinstance(row, Mapping):
            try:
                row = dict(row)
            except (TypeError, ValueError) as error:
                raise LoaderError(
                    f"provider row {source_order} is not an object"
                ) from error
        encoded = len(json.dumps(row, ensure_ascii=False, default=str).encode("utf-8"))
        if encoded > batch_bytes:
            raise LoaderError(
                f"{source_prefix}#row-{source_order + 1}: record exceeds loader batch_bytes={batch_bytes}"
            )
        if buffered and (len(buffered) >= batch_rows or buffered_bytes + encoded > batch_bytes):
            yield PhysicalBatch(tuple(buffered))
            buffered, buffered_bytes = [], 0
        buffered.append(PhysicalRecord(f"{source_prefix}#row-{source_order + 1}", source_order, row))
        buffered_bytes += encoded
    if buffered:
        yield PhysicalBatch(tuple(buffered))


def _provider_error_kind(error: BaseException) -> LoaderErrorKind:
    name = type(error).__name__.lower()
    message = str(error).lower()
    if "notfound" in name or "not found" in message or "404" in message:
        return LoaderErrorKind.NOT_FOUND
    return LoaderErrorKind.TERMINAL


def _metadata_revision(metadata: object) -> str | None:
    keys = ("commit_id", "commitId", "CommitId", "sha", "Sha", "SHA")
    if isinstance(metadata, Mapping):
        value = next((metadata.get(key) for key in keys if metadata.get(key)), None)
    else:
        value = next(
            (getattr(metadata, key) for key in keys if getattr(metadata, key, None)),
            None,
        )
    return None if value is None else str(value)


__all__ = [
    "LOADER_ENTRY_POINT_GROUP", "AcquiredDataset", "LoaderCatalog", "LoaderDefinition",
    "LoaderError", "LoaderErrorKind", "LoaderCapabilities", "LoaderResolutionChain", "LoaderSettings",
    "DatasetLoader", "LocalJsonLoader", "PhysicalBatch", "PhysicalRecord", "built_in_loader_definitions",
]
