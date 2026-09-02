from __future__ import annotations

import json

import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins.normalization.embedding import EmbeddingNormalization
from perf_benchmark.plugins.normalization.gsm8k import GSM8KNormalization
from perf_benchmark.plugins.normalization.longalpaca import LongAlpacaNormalization
from perf_benchmark.plugins.normalization.longbench_v1 import LongbenchV1Normalization
from perf_benchmark.plugins.normalization.openqa import OpenQANormalization
from perf_benchmark.plugins.normalization.rerank import RerankNormalization
from perf_benchmark.plugins.normalization.sharegpt import ShareGPTNormalization


class _Source:
    def __init__(self, records):
        self.records = records

    async def batches(self):
        table = pa.Table.from_pylist(self.records)
        orders = pa.array(range(len(self.records)), type=pa.int64())
        yield table.append_column(SOURCE_ORDER_COLUMN, orders).to_batches()[0]


async def _normalize(plugin, records, stage_context, tokenizer_path=None, settings=None):
    run = Run(name="normalization")
    values = dict(settings or {})
    if tokenizer_path is not None:
        values["tokenizer_path"] = str(tokenizer_path)
    ctx = stage_context("normalization", values, run)
    rows = []
    async for batch in plugin.transform(_Source(records), run, ctx):
        rows.extend(batch.to_pylist())
    return rows, ctx


async def test_dataset_usage_tokens_override_top_level_and_skip_tokenizer(
    stage_context,
    monkeypatch,
) -> None:
    def unexpected_load(_ctx):
        raise AssertionError("tokenizer must not be loaded")

    monkeypatch.setattr(
        "perf_benchmark.plugins.normalization._support.load_tokenizer",
        unexpected_load,
    )
    rows, _ = await _normalize(
        GSM8KNormalization(),
        [
            {
                "question": "one two",
                "answer": "three four",
                "usage": {"prompt_tokens": 101, "completion_tokens": 102},
                "input_tokens": 201,
                "output_tokens": 202,
            }
        ],
        stage_context,
    )

    assert rows[0]["estimated_input_tokens"] == 101
    assert rows[0]["reference_output_tokens"] == 102


async def test_dataset_top_level_tokens_skip_tokenizer(
    stage_context,
    monkeypatch,
) -> None:
    def unexpected_load(_ctx):
        raise AssertionError("tokenizer must not be loaded")

    monkeypatch.setattr(
        "perf_benchmark.plugins.normalization._support.load_tokenizer",
        unexpected_load,
    )
    rows, _ = await _normalize(
        LongAlpacaNormalization(),
        [
            {
                "instruction": "one two",
                "output": "three four",
                "input_tokens": 17,
                "output_tokens": 9,
            }
        ],
        stage_context,
    )

    assert rows[0]["estimated_input_tokens"] == 17
    assert rows[0]["reference_output_tokens"] == 9


async def test_explicit_output_tokens_override_dataset_count_but_validate_it(
    stage_context,
) -> None:
    rows, _ = await _normalize(
        LongbenchV1Normalization(),
        [
            {
                "question": "one two",
                "usage": {"prompt_tokens": 8, "completion_tokens": 99},
            }
        ],
        stage_context,
        settings={"output_tokens": 17},
    )
    assert rows[0]["estimated_input_tokens"] == 8
    assert rows[0]["reference_output_tokens"] == 17

    with pytest.raises(ValueError, match="completion_tokens"):
        await _normalize(
            LongbenchV1Normalization(),
            [
                {
                    "question": "one two",
                    "usage": {"prompt_tokens": 8, "completion_tokens": -1},
                }
            ],
            stage_context,
            settings={"output_tokens": 17},
        )


async def test_mixed_batch_uses_one_batch_tokenizer_call_for_missing_counts(
    stage_context,
    monkeypatch,
) -> None:
    calls = []

    class Encoding:
        def __init__(self, length):
            self.ids = [0] * length

    class BatchTokenizer:
        def encode_batch(self, values, *, add_special_tokens):
            calls.append((list(values), add_special_tokens))
            return [Encoding(len(value.split())) for value in values]

    monkeypatch.setattr(
        "perf_benchmark.plugins.normalization._support.load_tokenizer",
        lambda _ctx: BatchTokenizer(),
    )
    rows, _ = await _normalize(
        OpenQANormalization(),
        [
            {
                "question": "already counted",
                "chatgpt_answers": ["known output"],
                "input_tokens": 30,
                "output_tokens": 12,
            },
            {
                "question": "one two",
                "chatgpt_answers": ["three"],
            },
        ],
        stage_context,
    )

    assert [row["estimated_input_tokens"] for row in rows] == [30, 2]
    assert [row["reference_output_tokens"] for row in rows] == [12, 1]
    assert calls == [(["one two", "three"], False)]


@pytest.mark.parametrize(
    "record",
    [
        {"input_tokens": True, "output_tokens": 1},
        {"input_tokens": -1, "output_tokens": 1},
        {"input_tokens": 1.5, "output_tokens": 1},
        {"usage": {"prompt_tokens": "1", "completion_tokens": 1}},
    ],
)
async def test_dataset_token_fields_reject_invalid_values(
    record,
    stage_context,
    tokenizer_path,
) -> None:
    with pytest.raises((TypeError, ValueError), match="token"):
        await _normalize(
            OpenQANormalization(),
            [
                {
                    "question": "question",
                    "chatgpt_answers": ["answer"],
                    **record,
                }
            ],
            stage_context,
            tokenizer_path,
        )


async def _payload(ctx, row, name="request"):
    ctx.payloads.seal()
    ref = PayloadRef(
        row[f"{name}_payload_offset"],
        row[f"{name}_payload_bytes"],
    )
    return json.loads(bytes(ctx.payloads.view(ref)))


@pytest.mark.parametrize(
    ("plugin", "record", "settings", "kind", "payload", "input_tokens", "output_tokens"),
    [
        (
            GSM8KNormalization(),
            {"question": "one two", "answer": "three four"},
            {},
            "chat",
            {
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "one two\nPlease reason step by step, and put your final answer "
                            "within \\boxed{}."
                        ),
                    }
                ]
            },
            17,
            2,
        ),
        (
            LongbenchV1Normalization(),
            {"question": "one two"},
            {"output_tokens": 17},
            "chat",
            {"messages": [{"role": "user", "content": "one two"}]},
            2,
            17,
        ),
        (
            LongAlpacaNormalization(),
            {"instruction": "one two", "input": "three", "output": "four five"},
            {},
            "chat",
            {"messages": [{"role": "user", "content": "one two\nthree"}]},
            3,
            2,
        ),
        (
            EmbeddingNormalization(),
            {"input": ["one two", "three"]},
            {},
            "embedding",
            {"input": ["one two", "three"]},
            3,
            0,
        ),
        (
            RerankNormalization(),
            {"query": "one", "documents": ["two three", "four"]},
            {},
            "rerank",
            {"query": "one", "documents": ["two three", "four"]},
            4,
            0,
        ),
    ],
)
async def test_builtin_normalizers_map_valid_rows(
    plugin,
    record,
    settings,
    kind,
    payload,
    input_tokens,
    output_tokens,
    stage_context,
    tokenizer_path,
) -> None:
    rows, ctx = await _normalize(plugin, [record], stage_context, tokenizer_path, settings)
    assert len(rows) == 1
    assert rows[0]["input_kind"] == kind
    assert rows[0]["context_mode"] == "snapshot"
    assert rows[0]["estimated_input_tokens"] == input_tokens
    assert rows[0]["reference_output_tokens"] == output_tokens
    assert await _payload(ctx, rows[0]) == payload


@pytest.mark.parametrize(
    ("plugin", "record", "settings", "message"),
    [
        (GSM8KNormalization(), {"question": "q"}, {}, "answer"),
        (LongbenchV1Normalization(), {"question": "q"}, {}, "output_tokens"),
        (LongAlpacaNormalization(), {"instruction": "q", "output": 3}, {}, "output"),
        (EmbeddingNormalization(), {"input": []}, {}, "input"),
        (RerankNormalization(), {"query": "q", "documents": [3]}, {}, "documents"),
    ],
)
async def test_builtin_normalizers_reject_invalid_rows(
    plugin,
    record,
    settings,
    message,
    stage_context,
    tokenizer_path,
) -> None:
    with pytest.raises((TypeError, ValueError), match=message):
        await _normalize(plugin, [record], stage_context, tokenizer_path, settings)


_CONVERSATION = {
    "id": "conversation",
    "conversations": [
        {"from": "human", "value": "first question"},
        {"from": "gpt", "value": "recorded first answer"},
        {"from": "human", "value": "second question"},
        {"from": "gpt", "value": "recorded second answer"},
    ],
}


@pytest.mark.parametrize(
    ("settings", "mode", "turns", "has_recorded"),
    [
        ({}, "snapshot", 1, False),
        ({"multi_turn": True}, "recorded", 2, True),
        ({"multi_turn": True, "live_continuation": True}, "live", 2, False),
    ],
)
async def test_sharegpt_context_modes(
    settings,
    mode,
    turns,
    has_recorded,
    stage_context,
    tokenizer_path,
) -> None:
    rows, ctx = await _normalize(
        ShareGPTNormalization(),
        [_CONVERSATION],
        stage_context,
        tokenizer_path,
        settings,
    )
    assert [row["turn_order_key"] for row in rows] == list(range(turns))
    assert {row["context_mode"] for row in rows} == {mode}
    assert all(
        (row["recorded_response_payload_offset"] is not None) == has_recorded for row in rows
    )
    if mode == "snapshot":
        assert await _payload(ctx, rows[0]) == {
            "messages": [{"role": "user", "content": "first question"}],
        }
    else:
        assert await _payload(ctx, rows[1]) == {
            "role": "user",
            "content": "second question",
        }
    if has_recorded:
        assert await _payload(ctx, rows[0], "recorded_response") == {
            "role": "assistant",
            "content": "recorded first answer",
        }


@pytest.mark.parametrize(
    "conversation",
    [
        [],
        [{"from": "human", "value": "unpaired"}],
        [
            {"from": "gpt", "value": "wrong"},
            {"from": "human", "value": "order"},
        ],
    ],
)
async def test_sharegpt_rejects_incomplete_or_misordered_pairs(
    conversation, stage_context, tokenizer_path
) -> None:
    with pytest.raises(ValueError, match="pairs|alternate"):
        await _normalize(
            ShareGPTNormalization(),
            [{"id": "bad", "conversations": conversation}],
            stage_context,
            tokenizer_path,
        )


async def test_sharegpt_live_requires_multi_turn(stage_context, tokenizer_path) -> None:
    with pytest.raises(ValueError, match="requires multi_turn"):
        await _normalize(
            ShareGPTNormalization(),
            [_CONVERSATION],
            stage_context,
            tokenizer_path,
            {"live_continuation": True},
        )


async def test_sharegpt_uses_message_token_counts_without_tokenizer(
    stage_context,
    monkeypatch,
) -> None:
    conversation = {
        "id": "counted",
        "conversations": [
            {"from": "human", "value": "question", "token_count": 7},
            {"from": "gpt", "value": "answer", "token_count": 3},
        ],
    }

    def unexpected_load(_ctx):
        raise AssertionError("tokenizer must not be loaded")

    monkeypatch.setattr(
        "perf_benchmark.plugins.normalization._support.load_tokenizer",
        unexpected_load,
    )
    rows, _ = await _normalize(
        ShareGPTNormalization(),
        [conversation],
        stage_context,
    )

    assert rows[0]["estimated_input_tokens"] == 7
    assert rows[0]["reference_output_tokens"] == 3
