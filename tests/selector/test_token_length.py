import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA
from perf_benchmark.plugins.selector.token_length import TokenLengthSelector


def _batch():
    values = []
    for index, counts in enumerate(((21, 2), (22, 3), (20, 2), (25, 50))):
        values.append({
            "source_order": index, "session_id": f"s{index}", "turn_id": f"t{index}",
            "turn_ordinal": 0, "request_payload_ref": f"request:{index}:1",
            "request_payload_kind": "chat.messages-json-seq.v1",
            "request_payload_bytes": 1, "estimated_input_tokens": counts[0],
            "reference_output_tokens": counts[1], "created_at": None,
            "metadata_json": "{}",
        })
    return pa.RecordBatch.from_pylist(values, schema=CANONICAL_SCHEMA)


async def _source():
    yield _batch()


async def test_selector_uses_duckdb_strict_boundaries_and_limit(stage_context) -> None:
    run = Run(name="selector")
    ctx = stage_context("selector", {
        "input_tokens_gt": 20, "output_tokens_lt": 50, "limit": 2,
    }, run)

    rows = []
    async for batch in TokenLengthSelector().select(_source(), run, ctx):
        rows.extend(batch.to_pylist())

    assert [row["session_id"] for row in rows] == ["s0", "s1"]
    assert run.counts["selected"] == 2


async def test_selector_fails_when_supply_is_short(stage_context) -> None:
    run = Run(name="selector")
    stream = TokenLengthSelector().select(
        _source(), run,
        stage_context("selector", {
            "input_tokens_gt": 20, "output_tokens_lt": 50, "limit": 3,
        }, run),
    )
    with pytest.raises(ValueError, match="required 3"):
        _ = [batch async for batch in stream]
