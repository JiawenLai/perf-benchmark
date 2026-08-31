import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader


@pytest.mark.parametrize("builder,suffix", [
    ("text", ".txt"),
    ("csv", ".csv"),
    ("json", ".jsonl"),
    ("parquet", ".parquet"),
    ("arrow", ".arrow"),
])
async def test_hf_datasets_streams_common_formats(
    builder,
    suffix,
    tmp_path,
    stage_context,
) -> None:
    path = tmp_path / f"data{suffix}"
    table = pa.table({"question": ["first", "second"], "value": [1, 2]})
    if builder == "text":
        path.write_text("first\nsecond\n")
    elif builder == "csv":
        path.write_text("question,value\nfirst,1\nsecond,2\n")
    elif builder == "json":
        path.write_text("".join(
            json.dumps({"question": value, "value": index}) + "\n"
            for index, value in enumerate(("first", "second"), 1)
        ))
    elif builder == "parquet":
        pq.write_table(table, path)
    else:
        with path.open("wb") as stream:
            with pa.ipc.new_stream(stream, table.schema) as writer:
                writer.write_table(table)
    run = Run(name="loader")
    ctx = stage_context(
        "loader",
        {"dataset": builder, "data_files": [str(path)], "split": "train"},
        run,
    )
    source = await HFDatasetsLoader().open(run, ctx)
    try:
        rows = [
            row
            for batch in [batch async for batch in source.batches()]
            for row in batch.to_pylist()
        ]
    finally:
        cache_dir = source._backend.cache_dir
        await source.close()
    assert [row[SOURCE_ORDER_COLUMN] for row in rows] == [0, 1]
    assert not cache_dir.exists()
    assert run.event_counts["loader.batch.loaded"] >= 1


async def test_hf_datasets_orders_local_directory(tmp_path, stage_context) -> None:
    directory = tmp_path / "parts"
    directory.mkdir()
    (directory / "b.jsonl").write_text('{"question":"b"}\n')
    (directory / "a.jsonl").write_text('{"question":"a"}\n')
    run = Run(name="loader")
    ctx = stage_context(
        "loader",
        {"dataset": "json", "data_files": str(directory), "split": "train"},
        run,
    )
    source = await HFDatasetsLoader().open(run, ctx)
    try:
        rows = [
            row
            for batch in [batch async for batch in source.batches()]
            for row in batch.to_pylist()
        ]
    finally:
        await source.close()
    assert [row["question"] for row in rows] == ["a", "b"]


async def test_hf_json_rejects_array_file(tmp_path, stage_context) -> None:
    path = tmp_path / "data.json"
    path.write_text('[{"question":"not-jsonl"}]')
    ctx = stage_context(
        "loader",
        {"dataset": "json", "data_files": [str(path)], "split": "train"},
    )
    with pytest.raises(ValueError, match="extension"):
        await HFDatasetsLoader().open(Run(name="loader"), ctx)
