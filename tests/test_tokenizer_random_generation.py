from __future__ import annotations

from pathlib import Path
import json

import pytest

from perf_benchmark.core.models import ChatInput, CompletionInput, EmbeddingInput, RerankInput
from perf_benchmark.datasets.preparation import CanonicalRecordStore
from perf_benchmark.datasets.preparation.configuration import DatasetPreparationConfig
from perf_benchmark.datasets.preparation.preparer import DatasetPreparer
from perf_benchmark.datasets.preparation.routes import (
    resolve_preparation_route,
)
from perf_benchmark.datasets.preparation.configuration import derive_preparation_intent


class ReversibleTokenizer:
    vocab_size = 128
    all_special_ids = (0, 1)

    def decode(self, token_ids) -> str:
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool = False) -> list[int]:
        return [int(value[1:]) for value in text.split()] if text else []


def test_tokenizer_random_does_not_discover_dataset_profiles(
    tmp_path: Path, monkeypatch
) -> None:
    config = DatasetPreparationConfig(
        work_dir=tmp_path / "work",
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        generation={
            "kind": "tokenizer-random",
            "input_kind": "chat",
            "count": 1,
            "input_tokens": {"distribution": "constant", "value": 2},
            "requested_output_tokens": {"distribution": "constant", "value": 1},
        },
    )

    def fail_discovery():
        raise AssertionError("source-free generation must not discover Profiles")

    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.routes.ProfileCatalog.discover",
        fail_discovery,
    )

    prepared = DatasetPreparer(config.work_dir).prepare(
        config,
        route=resolve_preparation_route(
            derive_preparation_intent(config), profile_binding=None
        ),
        global_seed=2024,
        tokenizer=ReversibleTokenizer(),
    )

    assert len(tuple(CanonicalRecordStore.open_records(prepared))) == 1


@pytest.mark.parametrize(
    "input_kind,input_type,output",
    [
        ("chat", ChatInput, {"distribution": "constant", "value": 5}),
        ("completion", CompletionInput, {"distribution": "constant", "value": 5}),
        ("embedding", EmbeddingInput, None),
        ("rerank", RerankInput, None),
    ],
)
def test_tokenizer_random_publishes_canonical_inputs_and_current_token_facts(
    tmp_path: Path, input_kind: str, input_type: type, output
):
    generation = {
        "kind": "tokenizer-random",
        "input_kind": input_kind,
        "count": 3,
        "input_tokens": {"distribution": "constant", "value": 7},
    }
    if output is not None:
        generation["requested_output_tokens"] = output
    config = DatasetPreparationConfig(
        work_dir=tmp_path / "work",
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        generation=generation,
    )
    route = resolve_preparation_route(
        derive_preparation_intent(config), profile_binding=None
    )

    prepared = DatasetPreparer(config.work_dir).prepare_tokenizer_random(
        route, tokenizer=ReversibleTokenizer(), global_seed=17
    )

    records = tuple(CanonicalRecordStore.open_records(prepared))
    assert len(records) == 3
    assert all(isinstance(record.model_input, input_type) for record in records)
    assert [record.prepared_input_token_count for record in records] == [7, 7, 7]
    assert [record.requested_output_limit for record in records] == (
        [5, 5, 5] if output is not None else [None, None, None]
    )
    assert all(record.historical_usage.prompt_tokens is None for record in records)
    assert all(record.historical_usage.completion_tokens is None for record in records)


def test_specified_distribution_generation_persists_seed_and_frozen_config(tmp_path: Path):
    config = DatasetPreparationConfig(
        work_dir=tmp_path / "work",
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        generation={
            "kind": "tokenizer-random",
            "input_kind": "completion",
            "count": 2,
            "input_tokens": {"distribution": "uniform", "min": 2, "max": 4},
            "requested_output_tokens": {"distribution": "constant", "value": 3},
        },
    )
    route = resolve_preparation_route(
        derive_preparation_intent(config), profile_binding=None
    )
    prepared = DatasetPreparer(config.work_dir).prepare_tokenizer_random(
        route, tokenizer=ReversibleTokenizer(), global_seed=91
    )

    journal = CanonicalRecordStore.open_journal(prepared)
    assert journal.diagnostics["global_seed"] == "91"
    assert json.loads(journal.diagnostics["generation_config"]) == config.generation.model_dump(
        mode="json"
    )


def test_generation_rejects_empty_canonical_output():
    from perf_benchmark.datasets.preparation import PreparationJournal

    with pytest.raises(ValueError, match="no canonical records"):
        tuple(DatasetPreparer._count_generated((), PreparationJournal()))


def test_tokenizer_random_generated_sessions_carry_stable_membership(tmp_path: Path):
    config = DatasetPreparationConfig(
        work_dir=tmp_path / "work",
        tokenizer=tmp_path / "tokenizer",
        unit_kind="session",
        generation={
            "kind": "tokenizer-random",
            "input_kind": "chat",
            "count": 2,
            "input_tokens": {"distribution": "constant", "value": 3},
            "requested_output_tokens": {"distribution": "constant", "value": 2},
            "session": {"turns": {"distribution": "constant", "value": 2}},
        },
    )
    route = resolve_preparation_route(
        derive_preparation_intent(config), profile_binding=None
    )

    prepared = DatasetPreparer(config.work_dir).prepare_tokenizer_random(
        route, tokenizer=ReversibleTokenizer(), global_seed=5
    )
    records = tuple(CanonicalRecordStore.open_records(prepared))

    assert [record.conversation_key for record in records] == [
        "generated-session-0",
        "generated-session-0",
        "generated-session-1",
        "generated-session-1",
    ]
    assert [record.turn_ordinal for record in records] == [0, 1, 0, 1]
    assert all(record.generated_session for record in records)
