import pyarrow as pa
import pytest
import threading

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA
from perf_benchmark.plugins.selector.token_length import TokenLengthSelector


def _batch():
    values = []
    for index, counts in enumerate(((21, 2), (22, 3), (20, 2), (25, 50))):
        values.append({
            "source_order": index, "session_id": f"s{index}", "turn_id": f"t{index}",
            "turn_ordinal": 0, "input_kind": "chat", "context_mode": "snapshot",
            "request_payload_ref": f"request:{index}:1",
            "request_payload_bytes": 1, "estimated_input_tokens": counts[0],
            "recorded_response_payload_ref": None,
            "recorded_response_payload_bytes": None,
            "reference_output_tokens": counts[1], "created_at": None,
            "metadata_json": "{}",
        })
    return pa.RecordBatch.from_pylist(values, schema=CANONICAL_SCHEMA)


def _multi_batch():
    values = []
    for order, (session, ordinal, counts) in enumerate((
        ("keep", 0, (21, 2)),
        ("drop", 0, (25, 3)),
        ("keep", 1, (22, 4)),
        ("drop", 1, (19, 4)),
    )):
        values.append({
            "source_order": order,
            "session_id": session,
            "turn_id": f"{session}-{ordinal}",
            "turn_ordinal": ordinal,
            "input_kind": "chat",
            "context_mode": "recorded",
            "request_payload_ref": f"request:{order}:1",
            "request_payload_bytes": 1,
            "recorded_response_payload_ref": f"request:{order + 10}:1",
            "recorded_response_payload_bytes": 1,
            "estimated_input_tokens": counts[0],
            "reference_output_tokens": counts[1],
            "created_at": None,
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


async def test_selector_requires_every_turn_and_keeps_complete_session(
    stage_context,
) -> None:
    async def source():
        yield _multi_batch()

    run = Run(name="selector")
    rows = []
    async for batch in TokenLengthSelector().select(
        source(),
        run,
        stage_context("selector", {
            "input_tokens_gt": 20,
            "output_tokens_lt": 50,
            "limit": 1,
        }, run),
    ):
        rows.extend(batch.to_pylist())

    assert [(row["session_id"], row["turn_ordinal"]) for row in rows] == [
        ("keep", 0), ("keep", 1),
    ]
    assert run.counts["selected"] == 1
    assert run.counts["selected_turns"] == 2


async def test_selector_runs_duckdb_on_background_thread(
    stage_context,
    monkeypatch,
) -> None:
    import perf_benchmark.pipeline.async_duckdb as async_duckdb

    event_loop_thread = threading.get_ident()
    observed = []
    original = async_duckdb.duckdb_connection

    def checked(*args, **kwargs):
        observed.append(threading.get_ident())
        return original(*args, **kwargs)

    monkeypatch.setattr(async_duckdb, "duckdb_connection", checked)
    run = Run(name="selector")
    stream = TokenLengthSelector().select(
        _source(),
        run,
        stage_context("selector", {
            "input_tokens_gt": 20,
            "output_tokens_lt": 50,
            "limit": 1,
        }, run),
    )
    _ = [batch async for batch in stream]
    assert observed and all(thread != event_loop_thread for thread in observed)
