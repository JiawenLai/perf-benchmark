"""jsonl physical decode owned by the jsonl Loader Plugin."""

from __future__ import annotations

import json
from collections.abc import Iterator

from perf_benchmark.datasets.preparation.loaders.support import (
    LoaderError,
    _InputBatchBuilder,
    _profile_limits,
)
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch


def scan_jsonl_window(
    connection,
    root,
    files,
    source_order: list[int],
    plan,
) -> Iterator[ProfileInputBatch]:
    """Decode newline-delimited JSON object files into ProfileInputBatch values."""

    values = [str(item) for item in files]
    relation = connection.execute(
        "SELECT filename, json FROM read_json_objects(?, format=?, filename=true)",
        (values, "newline_delimited"),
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
            raw = row.pop("json")
            try:
                value = json.loads(raw)
            except (TypeError, json.JSONDecodeError) as error:
                raise LoaderError(
                    f"failed to decode JSON row {source_order[0]}"
                ) from error
            yield from builder.add(
                f"{filename or root}:row-{source_order[0] + 1}",
                source_order[0],
                value,
            )
            source_order[0] += 1
    yield from builder.finish()


__all__ = ["scan_jsonl_window"]
