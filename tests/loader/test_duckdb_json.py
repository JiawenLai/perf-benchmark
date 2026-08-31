import json

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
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
