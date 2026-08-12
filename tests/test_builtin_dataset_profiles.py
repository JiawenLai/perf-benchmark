from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from perf_benchmark.core.errors import ProfilePreparationError
from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    RerankInput,
    WorkloadView,
)
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    MediaLocator,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.preparer import DatasetPreparer
from perf_benchmark.datasets.preparation.routes import resolve_source_route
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
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction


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
    ("profile", "input_kind", "media_kinds"),
    [
        ("openai-completions", CanonicalInputKind.COMPLETION, ()),
        ("openai-embeddings", CanonicalInputKind.EMBEDDING, ()),
        ("openai-rerank", CanonicalInputKind.RERANK, ()),
        ("openai-audio", CanonicalInputKind.AUDIO, ("audio",)),
    ],
)
def test_independent_profiles_publish_strict_exact_definitions(profile, input_kind, media_kinds):
    definition = next(item for item in built_in_profile_definitions() if item.name == profile)

    assert definition.version == "2"
    assert definition.capabilities == ProfileCapabilities(
        input_kinds=(input_kind,),
        unit_kinds=("independent",),
        media_kinds=media_kinds,
    )
    with pytest.raises(ValidationError):
        definition.create({"legacy": True})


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


@pytest.mark.parametrize(
    ("profile", "row", "input_type"),
    [
        (
            "openai-completions",
            {"id": "c1", "prompt": "complete", "max_tokens": 9},
            CompletionInput,
        ),
        (
            "openai-embeddings",
            {"id": "e1", "input": ["one", "two"]},
            EmbeddingInput,
        ),
        (
            "openai-rerank",
            {"id": "r1", "query": "q", "documents": ["a", "b"]},
            RerankInput,
        ),
        (
            "openai-audio",
            {
                "id": "a1",
                "audio_path": "media/sample.wav",
                "format": "wav",
                "max_tokens": 7,
            },
            AudioInput,
        ),
    ],
)
def test_independent_profiles_prepare_canonical_artifacts_end_to_end(
    tmp_path, profile, row, input_type
):
    row = {
        **row,
        "token_name": "user-1",
        "created": "2026-08-07T10:30:00+00:00",
        "completed_at": "2026-08-07T10:30:01+00:00",
        "usage": {"prompt_tokens": 11, "completion_tokens": 4},
    }
    source = tmp_path / f"{profile}.jsonl"
    source.write_text(json.dumps(row) + "\n", encoding="utf-8")
    if profile == "openai-audio":
        media = tmp_path / "media" / "sample.wav"
        media.parent.mkdir()
        media.write_bytes(b"RIFF")

    prepared = DatasetPreparer(tmp_path / "work").prepare_source(
        source, resolve_source_route(profile=profile)
    )
    records = tuple(PreparedDatasetStore.open_records(prepared))

    assert len(records) == 1
    assert isinstance(records[0].model_input, input_type)
    assert records[0].source_request_id == row["id"]
    assert records[0].source_order == 0
    assert records[0].user_key == "user-1"
    assert records[0].source_created_at == datetime(2026, 8, 7, 10, 30, tzinfo=timezone.utc)
    assert records[0].source_completed_at == datetime(2026, 8, 7, 10, 30, 1, tzinfo=timezone.utc)
    assert records[0].historical_usage.prompt_tokens == 11
    assert records[0].historical_usage.completion_tokens == 4
    if profile == "openai-completions":
        assert records[0].model_input == CompletionInput("complete")
        assert records[0].requested_output_limit == 9
    if profile == "openai-embeddings":
        assert records[0].model_input == EmbeddingInput(("one", "two"))
        assert records[0].requested_output_limit is None
    if profile == "openai-rerank":
        assert records[0].model_input == RerankInput("q", ("a", "b"))
        assert records[0].requested_output_limit is None
    if profile == "openai-audio":
        assert records[0].model_input.media == MediaLocator(
            "audio",
            str((tmp_path / "media" / "sample.wav").resolve()),
            mime_type="audio/wav",
        )
        assert records[0].requested_output_limit == 7
    construction = WorkloadConstruction(WorkloadView.REQUEST)
    assert [item.candidate_id for item in PreparedDatasetStore.open_candidates(prepared, construction)] == [
        row["id"]
    ]
    assert PreparedDatasetStore.open_journal(prepared).counts == {
        "accepted_canonical_records": 1,
        "executable_session_population": 0,
        "rejected_records": 0,
        "request_projection_candidates": 1,
        "source_rows": 1,
        "source_session_population": 0,
    }


@pytest.mark.parametrize(
    "profile,row",
    [
        ("openai-completions", {"id": "c1", "request_body": "not-json", "prompt": "fallback"}),
        ("openai-embeddings", {"id": "e1", "request_body": 3, "input": "fallback"}),
        (
            "openai-rerank",
            {"id": "r1", "request_body": None, "query": "fallback", "documents": ["d"]},
        ),
        ("openai-audio", {"id": "a1", "request_body": "not-json", "audio_path": "fallback.wav"}),
    ],
)
def test_independent_profiles_fail_on_malformed_nested_request_body(tmp_path, profile, row):
    source = tmp_path / f"{profile}.jsonl"
    source.write_text(json.dumps(row) + "\n", encoding="utf-8")

    with pytest.raises(ProfilePreparationError) as caught:
        DatasetPreparer(tmp_path / "work").prepare_source(
            source, resolve_source_route(profile=profile)
        )
    assert caught.value.code == "profile_normalization_failed"
    assert caught.value.stage == "profile_normalization"
    assert not (tmp_path / "work" / "prepared").exists()


@pytest.mark.parametrize(
    "profile,row",
    [
        ("openai-completions", {"prompt": "complete"}),
        ("openai-embeddings", {"input": "embed"}),
        ("openai-rerank", {"query": "q", "documents": ["d"]}),
        ("openai-audio", {"audio_path": "sample.wav", "format": "wav"}),
    ],
)
def test_independent_profiles_fail_atomically_on_malformed_usage(tmp_path, profile, row):
    source = tmp_path / f"{profile}.jsonl"
    source.write_text(
        json.dumps({"id": "one", **row, "usage": "not-json"}) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ProfilePreparationError) as caught:
        DatasetPreparer(tmp_path / "work").prepare_source(
            source, resolve_source_route(profile=profile)
        )

    assert caught.value.code == "profile_normalization_failed"
    assert not (tmp_path / "work" / "prepared").exists()


def test_independent_profile_fallback_identities_and_source_order_are_deterministic(
    tmp_path,
):
    source = tmp_path / "embeddings.jsonl"
    source.write_text(
        "\n".join(json.dumps({"input": value}) for value in ("first", "second")) + "\n",
        encoding="utf-8",
    )
    route = resolve_source_route(profile="openai-embeddings")

    first = DatasetPreparer(tmp_path / "first").prepare_source(source, route)
    second = DatasetPreparer(tmp_path / "second").prepare_source(source, route)
    first_records = tuple(PreparedDatasetStore.open_records(first))
    second_records = tuple(PreparedDatasetStore.open_records(second))

    assert [item.source_request_id for item in first_records] == [
        item.source_request_id for item in second_records
    ]
    assert len({item.source_request_id for item in first_records}) == 2
    assert [item.source_order for item in first_records] == [0, 1]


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
