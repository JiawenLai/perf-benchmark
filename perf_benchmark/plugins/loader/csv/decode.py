"""csv physical decode owned by the csv Loader Plugin."""

from __future__ import annotations

from collections.abc import Iterator

from perf_benchmark.datasets.preparation.loaders.support import (
    LoaderError,
    _InputBatchBuilder,
    _profile_limits,
)
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch


def scan_csv_window(
    connection,
    root,
    files,
    source_order: list[int],
    plan,
) -> Iterator[ProfileInputBatch]:
    """Decode CSV files into ProfileInputBatch values."""

    values = [str(item) for item in files]
    relation = connection.execute(
        "SELECT * FROM read_csv(?, header=true, auto_detect=true, "
        "filename=true, union_by_name=true)",
        (values,),
    )
    limits = _profile_limits(plan)
    builder = _InputBatchBuilder(limits)
    for arrow_batch in relation.to_arrow_reader(plan.batch_rows):
        for row_index in range(arrow_batch.num_rows):
            row = {
                name: arrow_batch.column(name)[row_index].as_py()
                for name in arrow_batch.schema.names
            }
            filename = row.pop("filename", None)
            yield from builder.add(
                f"{filename or root}:row-{source_order[0] + 1}",
                source_order[0],
                row,
            )
            source_order[0] += 1
    yield from builder.finish()


__all__ = ["scan_csv_window"]
