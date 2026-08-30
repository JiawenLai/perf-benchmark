import pyarrow as pa

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA
from perf_benchmark.plugins.builtin.normalization.openqa import OpenQANormalization


async def _source(batch):
    yield batch


async def test_normalization_maps_arrow_and_adds_token_estimates(
    tokenizer_path, stage_context,
) -> None:
    raw = pa.RecordBatch.from_pylist([{
        "source_order": 0,
        "id": "sample",
        "question": "one two three",
        "chatgpt_answers": ["short answer"],
        "human_answers": [],
    }])
    run = Run(name="normalization")
    ctx = stage_context(
        "normalization", {"tokenizer_path": str(tokenizer_path)}, run
    )

    batches = [
        batch async for batch in OpenQANormalization().transform(_source(raw), run, ctx)
    ]

    assert batches[0].schema.equals(CANONICAL_SCHEMA)
    row = batches[0].to_pylist()[0]
    assert row["session_id"] == f"{run.id}:sample"
    assert row["turn_id"] == f"{run.id}:sample:turn-1"
    assert row["estimated_input_tokens"] == 3
    assert row["reference_output_tokens"] == 2
    assert run.event_counts["normalization.batch.completed"] == 1
