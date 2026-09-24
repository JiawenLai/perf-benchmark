from __future__ import annotations

from perf_benchmark.pipeline.context import NormalizationContext

import json

import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins.normalization.openai_messages import (
    OpenAIMessagesNormalization,
    parse_settings,
)


class _Source:
    def __init__(self, batches):
        self.values = batches

    @property
    def schema(self):
        return pa.Table.from_pylist(self.values[0]).schema.append(pa.field(SOURCE_ORDER_COLUMN, pa.int64()))

    async def close(self):
        pass

    async def batches(self):
        order = 0
        for records in self.values:
            table = pa.Table.from_pylist(records)
            orders = pa.array(range(order, order + len(records)), type=pa.int64())
            order += len(records)
            yield table.append_column(SOURCE_ORDER_COLUMN, orders).to_batches()[0]


def _record(identifier, session, created, content="hello"):
    return {
        "id": identifier,
        "token_name": session,
        "created": created,
        "messages": [{"role": "user", "content": content}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    }


async def _normalize(records, run_context, settings=None, *, batches=False):
    run = Run(name="openai-messages")
    values = settings or {}
    ctx = run_context("normalization", values, run)
    plugin_ctx = NormalizationContext(ctx.base_dir, ctx.cancellation)
    source = _Source(records if batches else [records])
    rows = []
    host = NormalizationHost(
        OpenAIMessagesNormalization(parse_settings(values)),
        run_id=run.id,
        payloads=ctx.payloads,
        events=ctx.events,
    )
    async for batch in host.transform(source, plugin_ctx):
        rows.extend(batch.to_pylist())
    return rows, ctx


async def _payload(ctx, row):
    ctx.payloads.seal()
    ref = PayloadRef(row["request_payload_offset"], row["request_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


async def test_single_turn_keeps_same_token_name_in_separate_sessions(
    run_context,
) -> None:
    first = _record("request-1", "source-session", 1_700_000_000)
    second = _record("request-2", "source-session", "2023-11-14T22:13:21Z")
    rows, _ = await _normalize([[first], [second]], run_context, batches=True)
    assert len({row["session_id"] for row in rows}) == 2
    assert [json.loads(row["metadata_json"])["source_session_id"] for row in rows] == [
        "source-session",
        "source-session",
    ]
    assert [row["estimated_input_tokens"] for row in rows] == [11, 11]
    assert [row["reference_output_tokens"] for row in rows] == [7, 7]
    assert all(row["created_at"].tzinfo is not None for row in rows)


async def test_snapshot_preserves_tools_tool_choice_and_tool_calls(run_context) -> None:
    record = _record("request", "session", 1_700_000_000)
    record["messages"] = [
        {"role": "system", "content": "system"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "result"},
    ]
    record["tools"] = [
        {
            "type": "function",
            "function": {"name": "lookup", "parameters": {"type": "object"}},
        }
    ]
    record["tool_choice"] = {"type": "function", "function": {"name": "lookup"}}
    rows, ctx = await _normalize([record], run_context)
    payload = await _payload(ctx, rows[0])
    assert payload["messages"][0]["role"] == "system"
    assert payload["messages"][1]["tool_calls"] == record["messages"][1]["tool_calls"]
    assert payload["messages"][2]["tool_call_id"] == "call-1"
    assert payload["tools"] == record["tools"]
    assert payload["tool_choice"] == record["tool_choice"]


async def test_declared_top_level_and_message_counts_skip_tokenizer(
    run_context,
    monkeypatch,
) -> None:
    record = _record("request", "session", 1_700_000_000)
    record.pop("usage")
    record["input_tokens"] = 23
    record["output_tokens"] = 5
    message_counted = _record("message-counted", "session", 1_700_000_001)
    message_counted.pop("usage")
    message_counted["messages"][0]["token_count"] = 13

    def unexpected_load(*args, **kwargs):
        raise AssertionError("tokenizer must not be loaded")

    monkeypatch.setattr(
        "perf_benchmark.pipeline.preparation.streaming.ModelTokenizer",
        unexpected_load,
    )
    rows, _ = await _normalize([record, message_counted], run_context)

    assert [row["estimated_input_tokens"] for row in rows] == [23, 13]
    assert [row["reference_output_tokens"] for row in rows] == [5, None]


async def test_multi_turn_emits_created_order_keys_without_sorting(run_context) -> None:
    records = [
        _record("a-later", "session-a", 30),
        _record("b-only", "session-b", 20),
        _record("a-earlier", "session-a", 10),
        _record("a-tied", "session-a", 10),
    ]
    rows, _ = await _normalize(records, run_context, {"multi_turn": True})
    source_ids = [json.loads(row["metadata_json"])["source_turn_id"] for row in rows]
    assert source_ids == ["a-later", "b-only", "a-earlier", "a-tied"]
    assert [row["turn_order_key"] for row in rows] == [30_000_000, 20_000_000, 10_000_000, 10_000_000]
    assert rows[0]["session_id"] == rows[2]["session_id"] == rows[3]["session_id"]
    assert rows[1]["session_id"] != rows[0]["session_id"]


async def test_live_continuation_is_explicitly_unsupported(run_context) -> None:
    with pytest.raises(ValueError, match="does not support live_continuation"):
        await _normalize(
            [_record("one", "session", 10)],
            run_context,
            {"multi_turn": True, "live_continuation": True},
        )


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda row: row.pop("id"), "id"),
        (lambda row: row.pop("token_name"), "token_name"),
        (lambda row: row.pop("created"), "created"),
        (lambda row: row.update(messages="bad"), "messages"),
        (lambda row: row.update(created="2026-01-01"), "timezone"),
    ],
)
async def test_invalid_records_fail(mutation, message, run_context) -> None:
    record = _record("one", "session", 10)
    mutation(record)
    with pytest.raises((TypeError, ValueError), match=message):
        await _normalize([record], run_context)
