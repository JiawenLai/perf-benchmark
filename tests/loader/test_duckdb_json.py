import json

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.dataset_cache import DatasetCache
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.plugins.loader import duckdb_json
from perf_benchmark.plugins.loader.duckdb_json import DuckDBJSONLoader


async def test_duckdb_json_streams_top_level_array(tmp_path, stage_context) -> None:
    path = tmp_path / "data.json"
    path.write_text(json.dumps([{"value": 1}, {"value": 2}]))
    run = Run(name="loader")
    ctx = stage_context(
        "loader",
        {"source": str(path), "format": "array"},
        run,
    )
    source = await DuckDBJSONLoader().open(run, ctx)
    try:
        rows = [
            row
            for batch in [batch async for batch in source.batches()]
            for row in batch.to_pylist()
        ]
    finally:
        await source.close()
    assert [row["value"] for row in rows] == [1, 2]
    assert [row[SOURCE_ORDER_COLUMN] for row in rows] == [0, 1]


async def test_duckdb_json_unifies_nested_schema_across_shards(
    tmp_path,
    stage_context,
) -> None:
    files = []
    for index, field in enumerate(("name", "description", "strict", "parameters")):
        path = tmp_path / f"{index}.json"
        path.write_text(json.dumps({
            "index": index,
            "tools": [{"function": {field: index}}],
        }))
        files.append(str(path))
    run = Run(name="loader")
    ctx = stage_context(
        "loader",
        {"source": files, "format": "unstructured"},
        run,
    )
    ctx.run.config["streaming"]["memory_limit"] = "512MB"

    source = await DuckDBJSONLoader().open(run, ctx)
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


async def test_duckdb_json_cache_hit_does_not_open_backend(
    tmp_path,
    stage_context,
    monkeypatch,
) -> None:
    path = tmp_path / "data.json"
    path.write_text(json.dumps([{"value": 1}]))
    monkeypatch.setattr(
        DatasetCache,
        "default_root",
        staticmethod(lambda: tmp_path / "cache"),
    )

    async def read() -> list[dict]:
        run = Run(name="loader")
        ctx = stage_context(
            "loader",
            {"source": str(path), "format": "array"},
            run,
        )
        ctx.run.config["streaming"]["dataset_cache"] = True
        source = await DuckDBJSONLoader().open(run, ctx)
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
        raise AssertionError("cache hit must not initialize DuckDB")

    monkeypatch.setattr(duckdb_json._DuckDBJSONPlan, "infer_schema", fail)
    monkeypatch.setattr(duckdb_json._DuckDBJSONPlan, "open_shard", fail)

    assert await read() == first
