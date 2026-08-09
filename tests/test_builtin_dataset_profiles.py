from __future__ import annotations

import pytest

from perf_benchmark.core.models import ChatInput, CompletionInput, EmbeddingInput, RerankInput
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileBatchContext,
    ProfileBatchLimits,
    ProfileInputBatch,
    canonical_records,
    normalize_profile_batch,
    source_record_batch,
)
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCapabilities,
    built_in_profile_definitions,
)


def _normalize(profile: str, row: dict[str, object], settings=None):
    definition = next(item for item in built_in_profile_definitions() if item.name == profile)
    batch = ProfileInputBatch(
        source_record_batch([row]),
        ProfileBatchContext(
            ("fixture:1",),
            (0,),
            1,
            ProfileBatchLimits(8, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )
    result = normalize_profile_batch(
        definition.create(settings or {}),
        batch,
        f"{definition.name}@{definition.version}",
        capabilities=definition.capabilities,
        unit_kind=definition.capabilities.unit_kinds[0],
    )
    return tuple(record for batch in result.batches for record in canonical_records(batch))


def test_all_supported_source_profiles_publish_typed_definitions():
    definitions = {item.name: item for item in built_in_profile_definitions()}

    assert {
        "openai-messages",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "openai-audio",
        "production-trace",
        "gsm8k",
        "openqa",
        "sharegpt-multi",
        "mt-bench",
        "loogle",
        "openai-conversation",
    }.issubset(definitions)
    assert all(isinstance(item.capabilities, ProfileCapabilities) for item in definitions.values())


@pytest.mark.parametrize(
    "profile,row,input_type",
    [
        (
            "openai-completions",
            {"id": "c1", "prompt": "complete", "usage": {"prompt_tokens": 2}},
            CompletionInput,
        ),
        ("openai-embeddings", {"id": "e1", "input": ["a", "b"]}, EmbeddingInput),
        (
            "openai-rerank",
            {"id": "r1", "query": "q", "documents": ["a", "b"]},
            RerankInput,
        ),
        ("gsm8k", {"id": "g1", "question": "2+2?", "answer": "4"}, ChatInput),
    ],
)
def test_independent_profiles_emit_canonical_records(profile, row, input_type):
    records = _normalize(profile, row)

    assert len(records) == 1
    assert isinstance(records[0].model_input, input_type)
    assert records[0].source_order == 0


def test_conversation_profile_expands_source_semantics_without_reader_wrapping():
    records = _normalize(
        "sharegpt-multi",
        {
            "id": "conversation-1",
            "conversations": [
                {"from": "human", "value": "question 1"},
                {"from": "gpt", "value": "answer 1"},
                {"from": "human", "value": "question 2"},
                {"from": "gpt", "value": "answer 2"},
            ],
        },
    )

    assert [record.conversation_key for record in records] == [
        "conversation-1",
        "conversation-1",
    ]
    assert [record.turn_ordinal for record in records] == [0, 1]
    assert [len(record.model_input.messages) for record in records] == [1, 3]
