"""arrow physical decode owned by the arrow Loader Plugin."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders.support import (
    LoaderError,
    DatasetLoadingPlan,
    _InputBatchBuilder,
    _profile_limits,
)
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch


def read_arrow_file(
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


def load_arrow_batches(files, plan, ordered_file_rows) -> Iterator[ProfileInputBatch]:
    """Decode Arrow IPC files into ProfileInputBatch values."""

    source_order = 0
    builder = _InputBatchBuilder(_profile_limits(plan))

    def reader(path):
        return read_arrow_file(path, plan)

    for source_ref, value in ordered_file_rows(files, plan, reader):
        yield from builder.add(source_ref, source_order, value)
        source_order += 1
    yield from builder.finish()


__all__ = ["load_arrow_batches", "read_arrow_file"]
