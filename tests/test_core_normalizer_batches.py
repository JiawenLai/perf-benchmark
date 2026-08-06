from __future__ import annotations

import json

import pytest

from perf_benchmark.datasets.adapters.openai_audio import OpenAIAudioNormalizer
from perf_benchmark.datasets.adapters.openai_completions import OpenAICompletionsNormalizer
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.adapters.openai_vectors import (
    OpenAIEmbeddingsNormalizer,
    OpenAIRerankNormalizer,
)
from perf_benchmark.datasets.adapters.production_trace import ProductionTraceNormalizer
from perf_benchmark.datasets.batches import RAW_SCHEMA, NORMALIZED_SCHEMA, raw_json_batch


@pytest.mark.parametrize(
    ("normalizer", "row"),
    [
        (
            OpenAIMessagesNormalizer(),
            {"id": "chat-1", "messages": [{"role": "user", "content": "hi"}]},
        ),
        (
            OpenAICompletionsNormalizer(),
            {"id": "completion-1", "prompt": "complete me"},
        ),
        (
            OpenAIEmbeddingsNormalizer(),
            {"id": "embedding-1", "input": ["one", "two"]},
        ),
        (
            OpenAIRerankNormalizer(),
            {"id": "rerank-1", "query": "q", "documents": ["a", "b"]},
        ),
        (
            OpenAIAudioNormalizer(),
            {"id": "audio-1", "audio_path": "sample.wav", "format": "wav"},
        ),
        (
            ProductionTraceNormalizer(
                body_allowlist=(),
                header_allowlist=(),
                max_record_bytes=4096,
                hmac_key="test-key",
            ),
            {
                "id": "trace-1",
                "request_body": {"messages": [{"role": "user", "content": "hi"}]},
            },
        ),
    ],
)
def test_core_normalizer_accepts_raw_arrow_batch(normalizer, row) -> None:
    batch = raw_json_batch(
        [f"fixture-{normalizer.name}:1"],
        [json.dumps(row, separators=(",", ":"))],
    )

    normalized = normalizer.normalize_batch(batch)

    assert batch.schema == RAW_SCHEMA
    assert normalized.schema == NORMALIZED_SCHEMA
    assert normalized.num_rows == 1
    assert normalized.column("source_request_id")[0].as_py() == row["id"]


def test_openai_messages_batch_normalizer_accepts_json_string_request_body() -> None:
    row = {
        "id": "chat-string-body",
        "request_body": json.dumps(
            {"messages": [{"role": "user", "content": "hello"}]}
        ),
    }

    normalized = OpenAIMessagesNormalizer().normalize_batch(
        raw_json_batch(["fixture.json:1"], [json.dumps(row)])
    )

    assert normalized.num_rows == 1
    assert normalized.column("source_request_id")[0].as_py() == "chat-string-body"


def test_openai_messages_batch_normalizer_rejects_malformed_json_request_body() -> None:
    row = {"id": "chat-bad-body", "request_body": "{not-json"}

    with pytest.raises(ValueError, match=r"fixture\.json:1"):
        OpenAIMessagesNormalizer().normalize_batch(
            raw_json_batch(["fixture.json:1"], [json.dumps(row)])
        )
