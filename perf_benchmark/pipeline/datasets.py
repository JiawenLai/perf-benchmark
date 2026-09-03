from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import re

import pyarrow as pa

from perf_benchmark.core.lifecycle import LOADER_BATCH_LOADED

SOURCE_ORDER_COLUMN = "__perf_source_order"


@dataclass(frozen=True, slots=True)
class _End:
    pass


_END = _End()


def _next(iterator):
    try:
        return next(iterator)
    except StopIteration:
        return _END


def _natural_path_key(path: Path) -> tuple[tuple[int, int | str], ...]:
    return tuple(
        (1, int(part)) if part.isdigit() else (0, part.casefold())
        for part in re.split(r"(\d+)", path.name)
    )


class PreparedDatasetSource:
    def __init__(self, dataset, batch_rows: int, ctx) -> None:
        if batch_rows <= 0:
            raise ValueError("hf-datasets batch_rows must be positive")
        self._dataset = dataset.with_format("arrow")
        self._batch_rows = batch_rows
        self._ctx = ctx
        self._raw_schema = dataset.features.arrow_schema
        if SOURCE_ORDER_COLUMN in self._raw_schema.names:
            raise ValueError(f"loader data contains reserved column {SOURCE_ORDER_COLUMN}")
        self._consumed = False
        self._closed = False

    @property
    def schema(self) -> pa.Schema:
        return self._raw_schema.append(pa.field(SOURCE_ORDER_COLUMN, pa.int64(), False))

    async def batches(self):
        if self._consumed:
            raise RuntimeError("dataset source can only be consumed once")
        self._consumed = True
        iterator = iter(self._dataset.iter(batch_size=self._batch_rows))
        order = 0
        batch_index = 0
        while not self._closed:
            value = await asyncio.to_thread(_next, iterator)
            if value is _END:
                break
            if not isinstance(value, pa.Table):
                raise TypeError("Hugging Face dataset did not produce an Arrow table")
            for batch in value.to_batches(max_chunksize=self._batch_rows):
                if not batch.schema.equals(self._raw_schema, check_metadata=False):
                    raise TypeError("dataset batches do not have one Arrow schema")
                orders = pa.array(range(order, order + batch.num_rows), type=pa.int64())
                order += batch.num_rows
                output = batch.append_column(SOURCE_ORDER_COLUMN, orders)
                await self._ctx.events.emit(
                    LOADER_BATCH_LOADED,
                    stage="loader",
                    data={
                        "batch_index": batch_index,
                        "rows": output.num_rows,
                        "source_bytes": output.nbytes,
                        "source_kind": "hf-datasets",
                    },
                )
                batch_index += 1
                yield output

    async def close(self) -> None:
        self._closed = True


def resolve_local_files(
    value: str | list[str] | tuple[str, ...],
    *,
    base_dir: Path,
    suffixes: frozenset[str],
) -> tuple[Path, ...]:
    requested = (value,) if isinstance(value, str) else tuple(value)
    files: list[Path] = []
    for item in requested:
        if not isinstance(item, str) or not item:
            raise TypeError("data_files must contain paths")
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = base_dir / path
        path = path.resolve()
        if path.is_dir():
            files.extend(
                candidate
                for candidate in sorted(path.iterdir(), key=_natural_path_key)
                if candidate.is_file() and candidate.suffix.lower() in suffixes
            )
        elif path.is_file() and path.suffix.lower() in suffixes:
            files.append(path)
        else:
            raise ValueError(f"unsupported or missing dataset path: {path}")
    if not files:
        raise ValueError("dataset contains no supported files")
    return tuple(files)


__all__ = ["PreparedDatasetSource", "SOURCE_ORDER_COLUMN", "resolve_local_files"]
