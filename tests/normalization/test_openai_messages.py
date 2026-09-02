from __future__ import annotations

import json

import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins.normalization.openai_messages import (
    OpenAIMessagesNormalization,
)


class _Source:
    def __init__(self, batches):
        self.values = batches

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


async def _normalize(records, stage_context, settings=None, *, batches=False):
    run = Run(name="openai-messages")
    ctx = stage_context("normalization", settings or {}, run)
    source = _Source(records if batches else [records])
    rows = []
    async for batch in OpenAIMessagesNormalization().transform(source, run, ctx):
        rows.extend(batch.to_pylist())
    return rows, ctx


async def _payload(ctx, row):
    ctx.payloads.seal()
    ref = PayloadRef(row["request_payload_offset"], row["request_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


async def test_single_turn_keeps_same_token_name_in_separate_sessions(
    stage_context,
) -> None:
    first = _record("request-1", "source-session", 1_700_000_000)
    second = _record("request-2", "source-session", "2023-11-14T22:13:21Z")
    rows, _ = await _normalize([[first], [second]], stage_context, batches=True)
    assert len({row["session_id"] for row in rows}) == 2
    assert [json.loads(row["metadata_json"])["source_session_id"] for row in rows] == [
        "source-session",
        "source-session",
    ]
    assert [row["estimated_input_tokens"] for row in rows] == [11, 11]
    assert [row["reference_output_tokens"] for row in rows] == [7, 7]
    assert all(row["created_at"].tzinfo is not None for row in rows)


async def test_snapshot_preserves_tools_tool_choice_and_tool_calls(stage_context) -> None:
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
    rows, ctx = await _normalize([record], stage_context)
    payload = await _payload(ctx, rows[0])
    assert payload["messages"][0]["role"] == "system"
    assert payload["messages"][1]["tool_calls"] == record["messages"][1]["tool_calls"]
    assert payload["messages"][2]["tool_call_id"] == "call-1"
    assert payload["tools"] == record["tools"]
    assert payload["tool_choice"] == record["tool_choice"]


async def test_top_level_tokens_are_used_without_loading_tokenizer(
    stage_context,
    monkeypatch,
) -> None:
    record = _record("request", "session", 1_700_000_000)
    record.pop("usage")
    record["input_tokens"] = 23
    record["output_tokens"] = 5

    def unexpected_load(_ctx):
        raise AssertionError("tokenizer must not be loaded")

    monkeypatch.setattr(
        "perf_benchmark.plugins.normalization._support.load_tokenizer",
        unexpected_load,
    )
    rows, _ = await _normalize([record], stage_context)

    assert rows[0]["estimated_input_tokens"] == 23
    assert rows[0]["reference_output_tokens"] == 5


async def test_message_token_counts_are_used_when_usage_is_missing(
    stage_context,
    monkeypatch,
) -> None:
    record = _record("request", "session", 1_700_000_000)
    record.pop("usage")
    record["messages"][0]["token_count"] = 13

    def unexpected_load(_ctx):
        raise AssertionError("tokenizer must not be loaded")

    monkeypatch.setattr(
        "perf_benchmark.plugins.normalization._support.load_tokenizer",
        unexpected_load,
    )
    rows, _ = await _normalize([record], stage_context)

    assert rows[0]["estimated_input_tokens"] == 13
    assert rows[0]["reference_output_tokens"] is None


async def test_multi_turn_emits_created_order_keys_without_sorting(stage_context) -> None:
    records = [
        _record("a-later", "session-a", 30),
        _record("b-only", "session-b", 20),
        _record("a-earlier", "session-a", 10),
    ]
    rows, _ = await _normalize(records, stage_context, {"multi_turn": True})
    source_ids = [json.loads(row["metadata_json"])["source_turn_id"] for row in rows]
    assert source_ids == ["a-later", "b-only", "a-earlier"]
    assert [row["turn_order_key"] for row in rows] == [30_000_000, 20_000_000, 10_000_000]
    assert rows[0]["session_id"] == rows[2]["session_id"]
    assert rows[1]["session_id"] != rows[0]["session_id"]


async def test_multi_turn_leaves_ambiguous_created_order_for_selector(stage_context) -> None:
    records = [
        _record("one", "session", 10),
        _record("two", "session", 10),
    ]
    rows, _ = await _normalize(records, stage_context, {"multi_turn": True})
    assert rows[0]["turn_order_key"] == rows[1]["turn_order_key"]


async def test_live_continuation_is_explicitly_unsupported(stage_context) -> None:
    with pytest.raises(ValueError, match="does not support live_continuation"):
        await _normalize(
            [_record("one", "session", 10)],
            stage_context,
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
async def test_invalid_records_fail(mutation, message, stage_context) -> None:
    record = _record("one", "session", 10)
    mutation(record)
    with pytest.raises((TypeError, ValueError), match=message):
        await _normalize([record], stage_context)
