import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.dataset_cache import DatasetCache
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.plugins.loader import hf_datasets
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
        await source.close()
    assert [row[SOURCE_ORDER_COLUMN] for row in rows] == [0, 1]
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


async def test_hf_json_unifies_nested_schema_across_local_shards(
    tmp_path,
    stage_context,
) -> None:
    files = []
    for index, field in enumerate(("a", "b", "c", "d")):
        path = tmp_path / f"{index}.jsonl"
        path.write_text(json.dumps({"index": index, "nested": {field: field}}) + "\n")
        files.append(str(path))
    run = Run(name="loader")
    ctx = stage_context(
        "loader",
        {"dataset": "json", "data_files": files, "split": "train"},
        run,
    )

    source = await HFDatasetsLoader().open(run, ctx)
    try:
        rows = [
            row
            async for batch in source.batches()
            for row in batch.to_pylist()
        ]
    finally:
        await source.close()

    assert [row["index"] for row in rows] == [0, 1, 2, 3]
    assert [row[SOURCE_ORDER_COLUMN] for row in rows] == [0, 1, 2, 3]
    assert set(rows[0]["nested"]) == {"a", "b", "c", "d"}


async def test_hf_json_rejects_array_file(tmp_path, stage_context) -> None:
    path = tmp_path / "data.json"
    path.write_text('[{"question":"not-jsonl"}]')
    ctx = stage_context(
        "loader",
        {"dataset": "json", "data_files": [str(path)], "split": "train"},
    )
    with pytest.raises(ValueError, match="extension"):
        await HFDatasetsLoader().open(Run(name="loader"), ctx)


async def test_hf_local_cache_hit_does_not_initialize_reader(
    tmp_path,
    stage_context,
    monkeypatch,
) -> None:
    path = tmp_path / "data.jsonl"
    path.write_text('{"question":"cached"}\n')
    monkeypatch.setattr(
        DatasetCache,
        "default_root",
        staticmethod(lambda: tmp_path / "cache"),
    )

    async def read() -> list[dict]:
        run = Run(name="loader")
        ctx = stage_context(
            "loader",
            {"dataset": "json", "data_files": [str(path)], "split": "train"},
            run,
        )
        ctx.run.config["streaming"]["dataset_cache"] = True
        source = await HFDatasetsLoader().open(run, ctx)
        try:
            return [
                row
                async for batch in source.batches()
                for row in batch.to_pylist()
            ]
        finally:
            await source.close()

    first = await read()

    def fail(*args, **kwargs):
        raise AssertionError("cache hit must not initialize HF Datasets")

    monkeypatch.setattr(hf_datasets._HFDatasetsPlan, "infer_schema", fail)
    monkeypatch.setattr(hf_datasets._HFDatasetsPlan, "open_shard", fail)

    assert await read() == first
