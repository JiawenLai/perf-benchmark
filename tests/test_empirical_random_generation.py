from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.preparation import CanonicalRecordStore
from perf_benchmark.datasets.preparation.configuration import (
    DatasetPreparationConfig,
    derive_preparation_intent,
)
from perf_benchmark.datasets.preparation.preparer import DatasetPreparer
from perf_benchmark.datasets.preparation.routes import resolve_preparation_route


class ReversibleTokenizer:
    vocab_size = 128
    all_special_ids = ()

    def encode(self, text: str, *, add_special_tokens: bool = False) -> list[int]:
        return [int(value[1:]) for value in text.split() if value]

    def decode(self, values) -> str:
        return " ".join(f"t{value}" for value in values)


def _row(request_id, text, prompt_tokens, completion_tokens, *, conversation="c1"):
    return {
        "id": request_id,
        "conversation_id": conversation,
        "messages": [{"role": "user", "content": text}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        "token_name": "user-1",
        "created": "2026-08-07T10:00:00+00:00",
        "sequence": 0 if request_id.endswith("one") or request_id == "one" else 1,
    }


def _config(tmp_path: Path, source: Path, *, input_kind="chat", unit_kind="independent"):
    return DatasetPreparationConfig(
        path=source,
        profile="openai-messages",
        tokenizer=tmp_path / "tokenizer",
        unit_kind=unit_kind,
        work_dir=tmp_path / "work",
        generation={
            "kind": "empirical-random",
            "input_kind": input_kind,
            "count": 4,
            "seed": 7,
            "sample_limit": 2,
            "max_turns": 8,
        },
    )


def test_independent_empirical_generation_preserves_archetypes_and_completion_evidence(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        "".join(
            json.dumps(_row(request_id, text, prompt, completion)) + "\n"
            for request_id, text, prompt, completion in (
                ("one", "t1", 3, 2),
                ("two", "t2 t3", 5, 4),
            )
        ),
        encoding="utf-8",
    )
    config = _config(tmp_path, source)
    route = resolve_preparation_route(derive_preparation_intent(config))

    prepared = DatasetPreparer(config.work_dir).prepare_empirical_random(
        route, tokenizer=ReversibleTokenizer()
    )
    records = tuple(CanonicalRecordStore.open_records(prepared))

    assert len(records) == 4
    assert all(isinstance(record.model_input, ChatInput) for record in records)
    assert {(record.model_input.messages[0].content, record.requested_output_limit) for record in records} <= {
        ("t1", 2),
        ("t2 t3", 4),
    }
    assert all(record.historical_usage.completion_tokens is None for record in records)
    assert {record.prepared_input_token_count for record in records} == {1, 2}


def test_empirical_session_generation_partitions_before_modeling_and_emits_membership(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        "".join(
            json.dumps(_row(request_id, text, prompt, completion, conversation="session")) + "\n"
            for request_id, text, prompt, completion in (
                ("one", "t1", 3, 2),
                ("two", "t2", 4, 3),
            )
        ),
        encoding="utf-8",
    )
    config = _config(tmp_path, source, unit_kind="session")
    route = resolve_preparation_route(derive_preparation_intent(config))

    prepared = DatasetPreparer(config.work_dir).prepare_empirical_random(
        route, tokenizer=ReversibleTokenizer()
    )
    records = tuple(CanonicalRecordStore.open_records(prepared))

    assert len(records) == 8
    assert all(record.generated_session for record in records)
    assert {record.conversation_key for record in records} == {"generated-session-0", "generated-session-1", "generated-session-2", "generated-session-3"}
    assert [record.turn_ordinal for record in records[:2]] == [0, 1]


def test_empirical_generative_mode_requires_historical_completion_evidence(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(_row("one", "t1", 3, None)) + "\n", encoding="utf-8")
    # JSON null is invalid for exact OpenAI Messages usage, so this failure occurs at preparation.
    config = _config(tmp_path, source)
    route = resolve_preparation_route(derive_preparation_intent(config))

    with pytest.raises(ValueError):
        DatasetPreparer(config.work_dir).prepare_empirical_random(
            route, tokenizer=ReversibleTokenizer()
        )
