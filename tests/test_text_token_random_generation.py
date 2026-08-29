from __future__ import annotations

from support import compile_preparation_dataset, dataset_plugin

import json
from pathlib import Path

import pytest

from perf_benchmark.core.models import CompletionInput
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.datasets.preparation.configuration import (
    DatasetPreparationConfig,
    derive_preparation_intent,
)
from perf_benchmark.datasets.preparation.generation import extract_canonical_text
from perf_benchmark.corpus.engine import CorpusEngine
from perf_benchmark.datasets.preparation.routes import (
    resolve_preparation_route,
)


class ReversibleTokenizer:
    vocab_size = 128
    all_special_ids = ()

    def encode(self, text: str, *, add_special_tokens: bool = False) -> list[int]:
        return [int(value[1:]) for value in text.split() if value]

    def decode(self, values) -> str:
        return " ".join(f"t{value}" for value in values)


def _source_row():
    return {
        "id": "source-1",
        "messages": [
            {"role": "system", "content": "t1"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "t2 t3"},
                    {"type": "image_url", "image_url": {"url": "source://image"}},
                ],
            },
            {"role": "assistant", "content": "t4"},
        ],
        "usage": {"prompt_tokens": 4, "completion_tokens": 1},
        "token_name": "user-1",
        "created": "2026-08-07T10:00:00+00:00",
        "tools": [{"type": "function", "function": {"name": "ignored"}}],
        "response_body_content": "historical response excluded",
    }


def test_canonical_text_extractor_preserves_model_input_order_and_excludes_non_input_facts():
    # This fixture is expressed as a canonical record so extraction cannot inspect raw fields.
    from perf_benchmark.corpus.normalization import (
        BatchContext,
        BatchLimits,
        InputBatch,
        canonical_records,
        normalize_batch,
        source_record_batch,
    )

    instance = dataset_plugin("openai-messages-dataset", path="source.jsonl")
    provider = instance.provider
    batch = InputBatch(
        source_record_batch([_source_row()]),
        BatchContext(
            ("source:1",),
            (0,),
            1,
            BatchLimits(8, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )
    normalized = normalize_batch(
        provider.create_normalizer(),
        batch,
        f"{instance.plugin}@{instance.version}",
        capabilities=provider.capabilities,
        unit_kind="independent",
    )
    record = next(canonical_records(next(normalized.batches)))

    assert extract_canonical_text(record) == "t1 t2 t3 t4"


def test_text_token_random_generates_deterministic_windows_from_canonical_source(tmp_path: Path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(_source_row()) + "\n", encoding="utf-8")
    config = DatasetPreparationConfig(
        path=source,
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        work_dir=tmp_path / "work",
        generation={
            "kind": "text-token-random",
            "input_kind": "completion",
            "count": 2,
            "input_tokens": {"distribution": "constant", "value": 3},
            "requested_output_tokens": {"distribution": "constant", "value": 2},
        },
    )
    instance = compile_preparation_dataset("openai-messages-dataset", config)
    route = resolve_preparation_route(
        derive_preparation_intent(config),
        dataset_provider=instance.provider,
    )
    preparer = CorpusEngine(config.work_dir)

    first = preparer.prepare_text_token_random(
        route,
        tokenizer=ReversibleTokenizer(),
        global_seed=11,
        dataset_identity=f"{instance.plugin}@{instance.version}",
    )
    second = preparer.prepare_text_token_random(
        route,
        tokenizer=ReversibleTokenizer(),
        global_seed=11,
        destination=tmp_path / "second",
        dataset_identity=f"{instance.plugin}@{instance.version}",
    )

    first_records = tuple(PreparedDatasetStore.open_records(first))
    second_records = tuple(PreparedDatasetStore.open_records(second))
    assert first_records == second_records
    assert all(isinstance(record.model_input, CompletionInput) for record in first_records)
    assert [record.model_input.prompt for record in first_records] == ["t1 t2 t3", "t2 t3 t4"]
    assert all(record.prepared_input_token_count == 3 for record in first_records)


def test_text_token_random_fails_when_canonical_model_input_has_no_text(tmp_path: Path):
    source = tmp_path / "source.jsonl"
    row = _source_row()
    row["messages"] = [
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "source://image"}}]}
    ]
    source.write_text(json.dumps(row) + "\n", encoding="utf-8")
    config = DatasetPreparationConfig(
        path=source,
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        work_dir=tmp_path / "work",
        generation={
            "kind": "text-token-random",
            "input_kind": "chat",
            "count": 1,
            "input_tokens": {"distribution": "constant", "value": 2},
            "requested_output_tokens": {"distribution": "constant", "value": 1},
        },
    )
    instance = compile_preparation_dataset("openai-messages-dataset", config)
    route = resolve_preparation_route(
        derive_preparation_intent(config),
        dataset_provider=instance.provider,
    )

    with pytest.raises(ValueError, match="no usable canonical text tokens"):
        CorpusEngine(config.work_dir).prepare_text_token_random(
            route,
            tokenizer=ReversibleTokenizer(),
            global_seed=2024,
            dataset_identity=f"{instance.plugin}@{instance.version}",
        )
