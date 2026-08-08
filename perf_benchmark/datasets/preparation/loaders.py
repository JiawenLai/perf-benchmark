from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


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


__all__ = [
    "DatasetLoader", "LoaderError", "PhysicalBatch", "PhysicalRecord",
]
