import json

from perf_benchmark.core.models import Run
from perf_benchmark.plugins.builtin.loader.openqa_jsonl import OpenQAJsonLinesLoader


async def test_loader_streams_duckdb_arrow_batches(tmp_path, stage_context) -> None:
    source = tmp_path / "openqa.jsonl"
    source.write_text("".join(
        json.dumps({"question": f"q{index}", "chatgpt_answers": ["a"]}) + "\n"
        for index in range(3)
    ))
    run = Run(name="loader")
    ctx = stage_context("loader", {"source": str(source)}, run)

    dataset = await OpenQAJsonLinesLoader().open(run, ctx)
    batches = [batch async for batch in dataset.batches()]
    await dataset.close()

    assert [batch.num_rows for batch in batches] == [2, 1]
    assert [row["source_order"] for batch in batches for row in batch.to_pylist()] == [0, 1, 2]
    assert run.event_counts["loader.batch.loaded"] == 2
