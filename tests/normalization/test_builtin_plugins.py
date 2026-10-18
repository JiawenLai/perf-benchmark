from __future__ import annotations

from perf_benchmark.pipeline.context import NormalizationContext

import json
from hashlib import sha256

import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins.normalization.embedding import (
    EmbeddingNormalization,
    parse_settings as parse_embedding_settings,
)
from perf_benchmark.plugins.normalization.gsm8k import (
    GSM8KNormalization,
    parse_settings as parse_gsm8k_settings,
)
from perf_benchmark.plugins.normalization.longalpaca import (
    LongAlpacaNormalization,
    parse_settings as parse_longalpaca_settings,
)
from perf_benchmark.plugins.normalization.longbench_v1 import (
    LongbenchV1Normalization,
    parse_settings as parse_longbench_settings,
)
from perf_benchmark.plugins.normalization.openqa import (
    OpenQANormalization,
    parse_settings as parse_openqa_settings,
)
from perf_benchmark.plugins.normalization.rerank import (
    RerankNormalization,
    parse_settings as parse_rerank_settings,
)
from perf_benchmark.plugins.normalization.sharegpt import (
    ShareGPTNormalization,
    parse_settings as parse_sharegpt_settings,
)


_PARSERS = {
    EmbeddingNormalization: parse_embedding_settings,
    GSM8KNormalization: parse_gsm8k_settings,
    LongAlpacaNormalization: parse_longalpaca_settings,
    LongbenchV1Normalization: parse_longbench_settings,
    OpenQANormalization: parse_openqa_settings,
    RerankNormalization: parse_rerank_settings,
    ShareGPTNormalization: parse_sharegpt_settings,
}


class _Source:
    def __init__(self, records):
        self.records = records
        self.fingerprint = sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()

    @property
    def schema(self):
        return pa.Table.from_pylist(self.records).schema.append(pa.field(SOURCE_ORDER_COLUMN, pa.int64()))

    async def close(self):
        pass

    async def batches(self):
        table = pa.Table.from_pylist(self.records)
        orders = pa.array(range(len(self.records)), type=pa.int64())
        yield table.append_column(SOURCE_ORDER_COLUMN, orders).to_batches()[0]


async def _normalize(plugin_type, records, run_context, tokenizer_path=None, settings=None):
    run = Run(name="normalization")
    values = dict(settings or {})
    if tokenizer_path is not None:
        values["tokenizer_path"] = str(tokenizer_path)
    ctx = run_context("normalization", values, run)
    plugin_ctx = NormalizationContext(ctx.base_dir, ctx.cancellation)
    plugin = plugin_type(_PARSERS[plugin_type](values))
    rows = []
    host = NormalizationHost(
        plugin,
        payloads=ctx.payloads,
        events=ctx.events,
    )
    async for batch in host.transform(_Source(records), plugin_ctx):
        rows.extend(batch.to_pylist())
    return rows, ctx


async def test_declared_tokens_take_precedence_and_skip_tokenizer(
    run_context,
    monkeypatch,
) -> None:
    def unexpected_load(*args, **kwargs):
        raise AssertionError("tokenizer must not be loaded")

    monkeypatch.setattr(
        "perf_benchmark.pipeline.preparation.streaming.ModelTokenizer",
        unexpected_load,
    )
    rows, _ = await _normalize(
        GSM8KNormalization,
        [
            {
                "question": "one two",
                "answer": "three four",
                "usage": {"prompt_tokens": 101, "completion_tokens": 102},
                "input_tokens": 201,
                "output_tokens": 202,
            },
            {
                "question": "one two",
                "answer": "three four",
                "usage": None,
                "input_tokens": 17,
                "output_tokens": 9,
            },
        ],
        run_context,
    )

    assert [row["estimated_input_tokens"] for row in rows] == [101, 17]
    assert [row["reference_output_tokens"] for row in rows] == [102, 9]


async def test_gsm8k_record_id_is_the_quality_request_id(run_context) -> None:
    rows, _ = await _normalize(
        GSM8KNormalization,
        [{"id": "gsm8k-7", "question": "q", "answer": "a", "input_tokens": 3, "output_tokens": 2}],
        run_context,
    )
    metadata = json.loads(rows[0]["metadata_json"])
    assert rows[0]["session_id"] == "gsm8k-7"
    assert rows[0]["turn_id"] == "gsm8k-7:turn-1"
    assert metadata["request_id"] == metadata["sample_id"] == "gsm8k-7"
    assert metadata["source_turn_id"] == "gsm8k-7:turn-1"


async def test_explicit_output_tokens_override_dataset_count_but_validate_it(
    run_context,
) -> None:
    rows, _ = await _normalize(
        LongbenchV1Normalization,
        [
            {
                "question": "one two",
                "usage": {"prompt_tokens": 8, "completion_tokens": 99},
            }
        ],
        run_context,
        settings={"output_tokens": 17},
    )
    assert rows[0]["estimated_input_tokens"] == 8
    assert rows[0]["reference_output_tokens"] == 99
    assert rows[0]["requested_output_tokens"] == 17

    with pytest.raises(ValueError, match="completion_tokens"):
        await _normalize(
            LongbenchV1Normalization,
            [
                {
                    "question": "one two",
                    "usage": {"prompt_tokens": 8, "completion_tokens": -1},
                }
            ],
            run_context,
            settings={"output_tokens": 17},
        )


async def test_mixed_batch_uses_one_batch_tokenizer_call_for_missing_counts(
    run_context,
    monkeypatch,
) -> None:
    calls = []

    class BatchTokenizer:
        fingerprint = "test-tokenizer"
        def count_batch(self, values):
            calls.append(list(values))
            return [len(value.split()) for value in values]

    monkeypatch.setattr(
        "perf_benchmark.pipeline.preparation.streaming.ModelTokenizer",
        lambda _path, **kwargs: BatchTokenizer(),
    )
    rows, _ = await _normalize(
        OpenQANormalization,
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
        run_context,
    )

    assert [row["estimated_input_tokens"] for row in rows] == [30, 2]
    assert [row["reference_output_tokens"] for row in rows] == [12, 1]
    assert calls == [["one two", "three"]]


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
    run_context,
    tokenizer_path,
) -> None:
    with pytest.raises((TypeError, ValueError), match="token"):
        await _normalize(
            OpenQANormalization,
            [
                {
                    "question": "question",
                    "chatgpt_answers": ["answer"],
                    **record,
                }
            ],
            run_context,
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
            GSM8KNormalization,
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
            LongbenchV1Normalization,
            {"question": "one two"},
            {"output_tokens": 17},
            "chat",
            {"messages": [{"role": "user", "content": "one two"}]},
            2,
            None,
        ),
        (
            LongAlpacaNormalization,
            {"instruction": "one two", "input": "three", "output": "four five"},
            {},
            "chat",
            {"messages": [{"role": "user", "content": "one two\nthree"}]},
            3,
            2,
        ),
        (
            EmbeddingNormalization,
            {"input": ["one two", "three"]},
            {},
            "embedding",
            {"input": ["one two", "three"]},
            3,
            0,
        ),
        (
            RerankNormalization,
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
    run_context,
    tokenizer_path,
) -> None:
    rows, ctx = await _normalize(plugin, [record], run_context, tokenizer_path, settings)
    assert len(rows) == 1
    assert rows[0]["input_kind"] == kind
    assert rows[0]["context_mode"] == "snapshot"
    assert rows[0]["estimated_input_tokens"] == input_tokens
    assert rows[0]["reference_output_tokens"] == output_tokens
    assert await _payload(ctx, rows[0]) == payload


@pytest.mark.parametrize(
    ("plugin", "record", "settings", "message"),
    [
        (GSM8KNormalization, {"question": "q"}, {}, "answer"),
        (LongbenchV1Normalization, {"question": "q"}, {}, "output_tokens"),
        (LongAlpacaNormalization, {"instruction": "q", "output": 3}, {}, "output"),
        (EmbeddingNormalization, {"input": []}, {}, "input"),
        (RerankNormalization, {"query": "q", "documents": [3]}, {}, "documents"),
    ],
)
async def test_builtin_normalizers_reject_invalid_rows(
    plugin,
    record,
    settings,
    message,
    run_context,
    tokenizer_path,
) -> None:
    with pytest.raises((TypeError, ValueError), match=message):
        await _normalize(plugin, [record], run_context, tokenizer_path, settings)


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
    run_context,
    tokenizer_path,
) -> None:
    rows, ctx = await _normalize(
        ShareGPTNormalization,
        [_CONVERSATION],
        run_context,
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
    conversation, run_context, tokenizer_path
) -> None:
    with pytest.raises(ValueError, match="pairs|alternate"):
        await _normalize(
            ShareGPTNormalization,
            [{"id": "bad", "conversations": conversation}],
            run_context,
            tokenizer_path,
        )


async def test_sharegpt_live_requires_multi_turn(run_context, tokenizer_path) -> None:
    with pytest.raises(ValueError, match="requires multi_turn"):
        await _normalize(
            ShareGPTNormalization,
            [_CONVERSATION],
            run_context,
            tokenizer_path,
            {"live_continuation": True},
        )


async def test_sharegpt_uses_message_token_counts_without_tokenizer(
    run_context,
    monkeypatch,
) -> None:
    conversation = {
        "id": "counted",
        "conversations": [
            {"from": "human", "value": "question", "token_count": 7},
            {"from": "gpt", "value": "answer", "token_count": 3},
        ],
    }

    def unexpected_load(*args, **kwargs):
        raise AssertionError("tokenizer must not be loaded")

    monkeypatch.setattr(
        "perf_benchmark.pipeline.preparation.streaming.ModelTokenizer",
        unexpected_load,
    )
    rows, _ = await _normalize(
        ShareGPTNormalization,
        [conversation],
        run_context,
    )

    assert rows[0]["estimated_input_tokens"] == 7
    assert rows[0]["reference_output_tokens"] == 3
