from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError
from support import dataset_plugin

from perf_benchmark.core.errors import DatasetProviderError
from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    RerankInput,
    WorkloadView,
)
from perf_benchmark.corpus import InputKind, MediaLocator
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.corpus.engine import CorpusEngine
from perf_benchmark.datasets.preparation.routes import resolve_source_route
from perf_benchmark.corpus.normalization import (
    BatchContext,
    BatchLimits,
    InputBatch,
    canonical_records,
    normalize_batch,
    source_record_batch,
)
from perf_benchmark.plugins.host.contracts import DatasetCapabilities
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction


def _instance(plugin: str, settings=None):
    config = {"path": "fixture.jsonl"}
    if settings is not None:
        config["settings"] = settings
    return dataset_plugin(plugin, **config)


def _normalize(plugin: str, row: dict[str, object], settings=None):
    instance = _instance(plugin, settings)
    provider = instance.provider
    batch = InputBatch(
        source_record_batch([row]),
        BatchContext(
            ("fixture:1",),
            (0,),
            1,
            BatchLimits(8, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )
    result = normalize_batch(
        provider.create_normalizer(),
        batch,
        f"{instance.plugin}@{instance.version}",
        capabilities=provider.capabilities,
        unit_kind=provider.capabilities.unit_kinds[0],
    )
    return tuple(record for batch in result.batches for record in canonical_records(batch))


def test_supported_source_plugins_publish_typed_providers():
    plugins = {
        "openai-messages-dataset",
        "openai-completions-dataset",
        "openai-embeddings-dataset",
        "openai-rerank-dataset",
        "openai-audio-dataset",
        "production-trace-dataset",
        "gsm8k-dataset",
        "openqa-dataset",
        "sharegpt-dataset",
        "mt-bench-dataset",
        "loogle-dataset",
        "openai-conversation-dataset",
    }
    providers = [
        _instance(
            plugin,
            {
                "body_allowlist": (),
                "header_allowlist": (),
                "hmac_key": "test-key",
            }
            if plugin == "production-trace-dataset"
            else None,
        ).provider
        for plugin in plugins
    ]
    assert all(isinstance(item.capabilities, DatasetCapabilities) for item in providers)
    assert all(item.create_normalizer is not None for item in providers)


@pytest.mark.parametrize(
    ("plugin", "input_kind", "media_kinds"),
    [
        ("openai-completions-dataset", InputKind.COMPLETION, ()),
        ("openai-embeddings-dataset", InputKind.EMBEDDING, ()),
        ("openai-rerank-dataset", InputKind.RERANK, ()),
        ("openai-audio-dataset", InputKind.AUDIO, ("audio",)),
    ],
)
def test_independent_plugins_publish_exact_capabilities(plugin, input_kind, media_kinds):
    instance = _instance(plugin)
    provider = instance.provider

    assert instance.version == "2"
    assert provider.capabilities == DatasetCapabilities(
        input_kinds=(input_kind,),
        unit_kinds=("independent",),
        media_kinds=media_kinds,
    )
    with pytest.raises(ValidationError):
        _instance(plugin, {"legacy": True})


@pytest.mark.parametrize(
    "plugin,row,input_type",
    [
        (
            "openai-completions-dataset",
            {"id": "c1", "prompt": "complete", "usage": {"prompt_tokens": 2}},
            CompletionInput,
        ),
        ("openai-embeddings-dataset", {"id": "e1", "input": ["a", "b"]}, EmbeddingInput),
        (
            "openai-rerank-dataset",
            {"id": "r1", "query": "q", "documents": ["a", "b"]},
            RerankInput,
        ),
        ("gsm8k-dataset", {"id": "g1", "question": "2+2?", "answer": "4"}, ChatInput),
    ],
)
def test_independent_plugins_emit_canonical_records(plugin, row, input_type):
    records = _normalize(plugin, row)

    assert len(records) == 1
    assert isinstance(records[0].model_input, input_type)
    assert records[0].source_order == 0


@pytest.mark.parametrize(
    ("plugin", "row", "input_type"),
    [
        (
            "openai-completions-dataset",
            {"id": "c1", "prompt": "complete", "max_tokens": 9},
            CompletionInput,
        ),
        (
            "openai-embeddings-dataset",
            {"id": "e1", "input": ["one", "two"]},
            EmbeddingInput,
        ),
        (
            "openai-rerank-dataset",
            {"id": "r1", "query": "q", "documents": ["a", "b"]},
            RerankInput,
        ),
        (
            "openai-audio-dataset",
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
def test_independent_plugins_prepare_canonical_artifacts_end_to_end(
    tmp_path, plugin, row, input_type
):
    row = {
        **row,
        "token_name": "user-1",
        "created": "2026-08-07T10:30:00+00:00",
        "completed_at": "2026-08-07T10:30:01+00:00",
        "usage": {"prompt_tokens": 11, "completion_tokens": 4},
    }
    source = tmp_path / f"{plugin}.jsonl"
    source.write_text(json.dumps(row) + "\n", encoding="utf-8")
    if plugin == "openai-audio-dataset":
        media = tmp_path / "media" / "sample.wav"
        media.parent.mkdir()
        media.write_bytes(b"RIFF")

    instance = dataset_plugin(plugin, path=source)
    prepared = CorpusEngine(tmp_path / "work").prepare_source(
        source,
        resolve_source_route(dataset=instance.provider),
        dataset_identity=f"{instance.plugin}@{instance.version}",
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
    if plugin == "openai-completions-dataset":
        assert records[0].model_input == CompletionInput("complete")
        assert records[0].requested_output_limit == 9
    if plugin == "openai-embeddings-dataset":
        assert records[0].model_input == EmbeddingInput(("one", "two"))
        assert records[0].requested_output_limit is None
    if plugin == "openai-rerank-dataset":
        assert records[0].model_input == RerankInput("q", ("a", "b"))
        assert records[0].requested_output_limit is None
    if plugin == "openai-audio-dataset":
        assert records[0].model_input.media == MediaLocator(
            "audio",
            str((tmp_path / "media" / "sample.wav").resolve()),
            mime_type="audio/wav",
        )
        assert records[0].requested_output_limit == 7
    construction = WorkloadConstruction(WorkloadView.REQUEST)
    assert [
        item.candidate_id for item in PreparedDatasetStore.open_candidates(prepared, construction)
    ] == [row["id"]]
    assert PreparedDatasetStore.open_ledger(prepared).counts == {
        "accepted_canonical_records": 1,
        "executable_session_population": 0,
        "rejected_records": 0,
        "request_projection_candidates": 1,
        "source_rows": 1,
        "source_session_population": 0,
    }


@pytest.mark.parametrize(
    "plugin,row",
    [
        ("openai-completions-dataset", {"id": "c1", "request_body": "not-json", "prompt": "fallback"}),
        ("openai-embeddings-dataset", {"id": "e1", "request_body": 3, "input": "fallback"}),
        (
            "openai-rerank-dataset",
            {"id": "r1", "request_body": None, "query": "fallback", "documents": ["d"]},
        ),
        ("openai-audio-dataset", {"id": "a1", "request_body": "not-json", "audio_path": "fallback.wav"}),
    ],
)
def test_independent_plugins_fail_on_malformed_nested_request_body(tmp_path, plugin, row):
    source = tmp_path / f"{plugin}.jsonl"
    source.write_text(json.dumps(row) + "\n", encoding="utf-8")

    with pytest.raises(DatasetProviderError) as caught:
        instance = dataset_plugin(plugin, path=source)
        CorpusEngine(tmp_path / "work").prepare_source(
            source,
            resolve_source_route(dataset=instance.provider),
            dataset_identity=f"{instance.plugin}@{instance.version}",
        )
    assert caught.value.code == "dataset_normalization_failed"
    assert caught.value.stage == "dataset_normalization"
    assert not (tmp_path / "work" / "prepared").exists()


@pytest.mark.parametrize(
    "plugin,row",
    [
        ("openai-completions-dataset", {"prompt": "complete"}),
        ("openai-embeddings-dataset", {"input": "embed"}),
        ("openai-rerank-dataset", {"query": "q", "documents": ["d"]}),
        ("openai-audio-dataset", {"audio_path": "sample.wav", "format": "wav"}),
    ],
)
def test_independent_plugins_fail_atomically_on_malformed_usage(tmp_path, plugin, row):
    source = tmp_path / f"{plugin}.jsonl"
    source.write_text(
        json.dumps({"id": "one", **row, "usage": "not-json"}) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(DatasetProviderError) as caught:
        instance = dataset_plugin(plugin, path=source)
        CorpusEngine(tmp_path / "work").prepare_source(
            source,
            resolve_source_route(dataset=instance.provider),
            dataset_identity=f"{instance.plugin}@{instance.version}",
        )

    assert caught.value.code == "dataset_normalization_failed"
    assert not (tmp_path / "work" / "prepared").exists()


def test_independent_plugin_fallback_identities_and_source_order_are_deterministic(
    tmp_path,
):
    source = tmp_path / "embeddings.jsonl"
    source.write_text(
        "\n".join(json.dumps({"input": value}) for value in ("first", "second")) + "\n",
        encoding="utf-8",
    )
    instance = dataset_plugin("openai-embeddings-dataset", path=source)
    route = resolve_source_route(dataset=instance.provider)

    identity = f"{instance.plugin}@{instance.version}"
    first = CorpusEngine(tmp_path / "first").prepare_source(
        source, route, dataset_identity=identity
    )
    second = CorpusEngine(tmp_path / "second").prepare_source(
        source, route, dataset_identity=identity
    )
    first_records = tuple(PreparedDatasetStore.open_records(first))
    second_records = tuple(PreparedDatasetStore.open_records(second))

    assert [item.source_request_id for item in first_records] == [
        item.source_request_id for item in second_records
    ]
    assert len({item.source_request_id for item in first_records}) == 2
    assert [item.source_order for item in first_records] == [0, 1]


def test_conversation_plugin_expands_source_semantics_without_reader_wrapping():
    records = _normalize(
        "sharegpt-dataset",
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
