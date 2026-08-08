from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import chain
from pathlib import Path



def iter_disk_sorted_files(root: Path, *, recursive: bool, suffixes: set[str]):
    """Yield deterministic source files without crossing the preparation boundary."""
    iterator = root.rglob("*") if recursive else root.glob("*")
    yield from sorted(
        (item for item in iterator if item.is_file() and item.suffix.lower() in suffixes),
        key=lambda item: item.relative_to(root).as_posix(),
    )


class LoaderError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PhysicalRecord:
    source_ref: str
    source_order: int
    value: object


@dataclass(frozen=True, slots=True)
class PhysicalBatch:
    records: tuple[PhysicalRecord, ...]
    provenance: "DatasetProvenance"


@dataclass(frozen=True, slots=True)
class DatasetProvenance:
    provider: str
    locator: str
    resolved_revision: str | None = None
    integrity: Mapping[str, str] | None = None


class DatasetLoader:
    """Fixed local file loader backed by DuckDB and PyArrow.

    It deliberately has no catalog, entry point, or per-format implementation slot.  Source
    format is inferred from one unambiguous suffix and every result is yielded as a bounded
    ``PhysicalBatch``.
    """

    name = "duckdb-pyarrow"
    version = "1"
    _SUPPORTED = frozenset({".csv", ".json", ".jsonl", ".parquet", ".arrow", ".xlsx"})

    def __init__(self, *, batch_rows: int = 1024, batch_bytes: int = 8 * 1024 * 1024) -> None:
        if batch_rows <= 0 or batch_bytes <= 0:
            raise ValueError("dataset loader batch bounds must be positive")
        self.batch_rows = batch_rows
        self.batch_bytes = batch_bytes
        self.last_acquired: DatasetProvenance | None = None

    def load(self, source: str | Path) -> Iterator[PhysicalBatch]:
        try:
            import duckdb
        except ImportError as error:
            raise LoaderError("Dataset Loading requires duckdb") from error
        source_text = str(source)
        path = Path(source_text).expanduser().resolve()
        if not path.exists() and (
            "/" in source_text or source_text.startswith(("hf:", "huggingface:", "modelscope:"))
        ):
            yield from self._load_remote(source_text)
            return
        integrity = None
        if path.is_file():
            facts = path.stat()
            integrity = {
                "size_bytes": str(facts.st_size),
                "mtime_ns": str(facts.st_mtime_ns),
            }
        self.last_acquired = DatasetProvenance("local", str(path), integrity=integrity)
        files = iter((path,)) if path.is_file() else (
            item
            for item in iter_disk_sorted_files(path, recursive=True, suffixes=set(self._SUPPORTED))
            if not any(part.startswith(".") for part in item.relative_to(path).parts)
        )
        first = next(files, None)
        if first is None:
            raise LoaderError(f"dataset source contains no supported files: {path}")
        physical_format = first.suffix.lower()
        if physical_format == ".xlsx":
            yield from self._load_xlsx(chain((first,), files), path)
            return
        if physical_format == ".arrow":
            yield from self._load_arrow(chain((first,), files), path)
            return
        connection = duckdb.connect()
        connection.execute("SET memory_limit='128MB'")
        connection.execute("SET threads=2")
        connection.execute("SET preserve_insertion_order=false")
        try:
            source_order = [0]
            window = []
            for file in chain((first,), files):
                if file.suffix.lower() != physical_format:
                    raise LoaderError(
                        "dataset source contains multiple formats; one CSV, JSON, JSONL, "
                        "Parquet, or Arrow format is required"
                    )
                window.append(file)
                if len(window) >= 64:
                    yield from self._scan_window(connection, path, window, physical_format, source_order)
                    window.clear()
            if window:
                yield from self._scan_window(connection, path, window, physical_format, source_order)
        except LoaderError:
            raise
        except Exception as error:
            raise LoaderError(f"failed to scan dataset source {path}: {type(error).__name__}") from error
        finally:
            connection.close()

    def _scan_window(self, connection, root, files, physical_format, source_order):
        values = [str(item) for item in files]
        if physical_format == ".parquet":
            relation = connection.execute("SELECT * FROM read_parquet(?, filename=true)", (values,))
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
            raise LoaderError("unsupported physical dataset format")
        provenance = self._require_provenance()
        buffered: list[PhysicalRecord] = []
        buffered_bytes = 0
        for arrow_batch in relation.to_arrow_reader(1):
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
                        raise LoaderError(f"failed to decode JSON row {source_order[0]}") from error
                else:
                    value = row
                encoded = len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
                if encoded > self.batch_bytes:
                    raise LoaderError(
                        f"dataset row {source_order[0]} exceeds batch_bytes={self.batch_bytes}"
                    )
                if buffered and (
                    len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes
                ):
                    yield PhysicalBatch(tuple(buffered), provenance)
                    buffered, buffered_bytes = [], 0
                buffered.append(PhysicalRecord(f"{filename or root}:row-{source_order[0] + 1}", source_order[0], value))
                buffered_bytes += encoded
                source_order[0] += 1
        if buffered:
            yield PhysicalBatch(tuple(buffered), provenance)

    def _load_xlsx(self, files, root) -> Iterator[PhysicalBatch]:
        try:
            import openpyxl
        except ImportError as error:
            raise LoaderError("XLSX loading requires openpyxl") from error
        source_order = 0
        provenance = self._require_provenance()
        for path in files:
            workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
            try:
                sheet = workbook.active
                rows = sheet.iter_rows(values_only=True)
                headers = tuple(str(value) if value is not None else "" for value in next(rows))
                if not headers or any(not value for value in headers):
                    raise LoaderError(f"XLSX header must be non-empty: {path}")
                buffered: list[PhysicalRecord] = []
                buffered_bytes = 0
                for row_number, values in enumerate(rows, start=2):
                    value = dict(zip(headers, values))
                    encoded = len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
                    if encoded > self.batch_bytes:
                        raise LoaderError(f"{path}:row-{row_number} exceeds batch_bytes={self.batch_bytes}")
                    if buffered and (len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes):
                        yield PhysicalBatch(tuple(buffered), provenance)
                        buffered, buffered_bytes = [], 0
                    buffered.append(PhysicalRecord(f"{path}:row-{row_number}", source_order, value))
                    buffered_bytes += encoded
                    source_order += 1
                if buffered:
                    yield PhysicalBatch(tuple(buffered), provenance)
            finally:
                workbook.close()

    def _load_arrow(self, files, root) -> Iterator[PhysicalBatch]:
        try:
            import pyarrow as arrow
            import pyarrow.ipc as ipc
        except ImportError as error:
            raise LoaderError("Arrow loading requires pyarrow") from error
        source_order = 0
        provenance = self._require_provenance()
        for path in files:
            with arrow.memory_map(str(path), "r") as stream:
                try:
                    reader = ipc.open_stream(stream)
                    batches = iter(reader)
                except arrow.ArrowInvalid:
                    stream.seek(0)
                    reader = ipc.open_file(stream)
                    batches = (reader.get_batch(index) for index in range(reader.num_record_batches))
                for arrow_batch in batches:
                    buffered: list[PhysicalRecord] = []
                    buffered_bytes = 0
                    for row_index in range(arrow_batch.num_rows):
                        if arrow_batch.slice(row_index, 1).nbytes > self.batch_bytes:
                            raise LoaderError(
                                f"{path}:row-{source_order + 1} exceeds "
                                f"batch_bytes={self.batch_bytes}"
                            )
                        value = {
                            name: arrow_batch.column(name)[row_index].as_py()
                            for name in arrow_batch.schema.names
                        }
                        encoded = len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
                        if encoded > self.batch_bytes:
                            raise LoaderError(f"{path}:row-{source_order + 1} exceeds batch_bytes={self.batch_bytes}")
                        if buffered and (len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes):
                            yield PhysicalBatch(tuple(buffered), provenance)
                            buffered, buffered_bytes = [], 0
                        buffered.append(PhysicalRecord(f"{path}:row-{source_order + 1}", source_order, value))
                        buffered_bytes += encoded
                        source_order += 1
                    if buffered:
                        yield PhysicalBatch(tuple(buffered), provenance)

    def _load_remote(self, locator: str) -> Iterator[PhysicalBatch]:
        provider, repository, revision = _parse_remote_locator(locator)
        try:
            from datasets import load_dataset
        except ImportError:
            load_dataset = None
        if load_dataset is not None and provider in {None, "huggingface"}:
            try:
                rows = load_dataset(
                    repository,
                    revision=revision,
                    split="train",
                    streaming=True,
                )
            except Exception:
                rows = None
            if rows is not None:
                provenance = DatasetProvenance(
                    "huggingface",
                    repository,
                    resolved_revision=revision,
                    integrity={"revision": revision},
                )
                self.last_acquired = provenance
                yield from self._rows_to_batches(rows, provenance)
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
        yield from self._rows_to_batches(rows, provenance)

    def _rows_to_batches(
        self, rows, provenance: DatasetProvenance
    ) -> Iterator[PhysicalBatch]:
        source_prefix = f"{provenance.provider}://{provenance.locator}"
        buffered: list[PhysicalRecord] = []
        buffered_bytes = 0
        for source_order, row in enumerate(rows):
            if hasattr(row, "as_py"):
                row = row.as_py()
            if not isinstance(row, Mapping):
                try:
                    row = dict(row)
                except (TypeError, ValueError) as error:
                    raise LoaderError(f"provider row {source_order} is not an object") from error
            encoded = len(json.dumps(row, ensure_ascii=False, default=str).encode("utf-8"))
            if encoded > self.batch_bytes:
                raise LoaderError(
                    f"{source_prefix}#row-{source_order + 1} exceeds batch_bytes={self.batch_bytes}"
                )
            if buffered and (len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes):
                yield PhysicalBatch(tuple(buffered), provenance)
                buffered, buffered_bytes = [], 0
            buffered.append(PhysicalRecord(f"{source_prefix}#row-{source_order + 1}", source_order, row))
            buffered_bytes += encoded
        if buffered:
            yield PhysicalBatch(tuple(buffered), provenance)

    def _require_provenance(self) -> DatasetProvenance:
        if self.last_acquired is None:
            raise RuntimeError("dataset provenance is unavailable before source acquisition")
        return self.last_acquired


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


__all__ = [
    "DatasetLoader", "DatasetProvenance", "LoaderError", "PhysicalBatch", "PhysicalRecord",
]
