from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from support import compile_preparation_dataset

from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.datasets.preparation.configuration import (
    DatasetPreparationConfig,
    derive_preparation_intent,
)
from perf_benchmark.corpus.engine import CorpusEngine
from perf_benchmark.datasets.preparation.routes import (
    resolve_preparation_route,
)


class ReversibleTokenizer:
    vocab_size = 128
    all_special_ids = (0, 1)

    def encode(self, text: str, *, add_special_tokens: bool = False) -> list[int]:
        return [int(value[1:]) for value in text.split()] if text else []

    def decode(self, values) -> str:
        return " ".join(f"t{value}" for value in values)


def _route(config):
    plugin = "generated-dataset" if config.path is None else "openai-messages-dataset"
    instance = compile_preparation_dataset(plugin, config)
    return resolve_preparation_route(
        derive_preparation_intent(config), dataset_provider=instance.provider
    ), instance


def _records(reference):
    return tuple(PreparedDatasetStore.open_records(reference))


def test_generation_seed_is_rejected_at_both_configuration_boundaries(tmp_path: Path):
    generation = {
        "kind": "tokenizer-random",
        "input_kind": "completion",
        "count": 2,
        "seed": 17,
        "input_tokens": {"distribution": "constant", "value": 3},
        "requested_output_tokens": {"distribution": "constant", "value": 2},
    }
    with pytest.raises(ValidationError, match="seed"):
        DatasetConfig(
            generation=generation,
            tokenizer={"path": tmp_path / "tokenizer"},
            work_dir=tmp_path / "work",
        )
    with pytest.raises(ValidationError, match="seed"):
        DatasetPreparationConfig(
            generation=generation,
            tokenizer=tmp_path / "tokenizer",
            unit_kind="independent",
            work_dir=tmp_path / "work",
        )


def test_source_preparation_cache_key_uses_global_seed(tmp_path: Path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        json.dumps(
            {
                "id": "row",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "token_name": "user-1",
                "created": "2026-08-07T10:00:00+00:00",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    config = DatasetPreparationConfig(
        path=source,
        unit_kind="independent",
        work_dir=tmp_path / "work",
    )
    preparer = CorpusEngine(config.work_dir)
    route, instance = _route(config)
    first = preparer.prepare(
        config, route=route, global_seed=1, dataset_identity=instance.manifest()
    )
    second = preparer.prepare(
        config, route=route, global_seed=999, dataset_identity=instance.manifest()
    )

    assert second.artifact_identity == first.artifact_identity
    assert second.location != first.location


def test_tokenizer_random_uses_global_seed_and_is_domain_isolated(tmp_path: Path):
    base = {
        "kind": "tokenizer-random",
        "input_kind": "completion",
        "count": 16,
        "input_tokens": {"distribution": "uniform", "min": 2, "max": 8},
        "requested_output_tokens": {"distribution": "uniform", "min": 1, "max": 5},
    }
    first_config = DatasetPreparationConfig(
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        work_dir=tmp_path / "work",
        generation=base,
    )
    changed_output_config = DatasetPreparationConfig(
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        work_dir=tmp_path / "work",
        generation={
            **base,
            "requested_output_tokens": {"distribution": "constant", "value": 4},
        },
    )
    preparer = CorpusEngine(tmp_path / "work")
    first_route, first_instance = _route(first_config)
    changed_route, changed_instance = _route(changed_output_config)
    first = preparer.prepare_tokenizer_random(
        first_route, tokenizer=ReversibleTokenizer(), global_seed=17,
        dataset_identity=first_instance.plugin,
        destination=tmp_path / "first"
    )
    changed = preparer.prepare_tokenizer_random(
        changed_route, tokenizer=ReversibleTokenizer(), global_seed=17,
        dataset_identity=changed_instance.plugin,
        destination=tmp_path / "changed"
    )
    different_seed = preparer.prepare_tokenizer_random(
        first_route, tokenizer=ReversibleTokenizer(), global_seed=18,
        dataset_identity=first_instance.plugin,
        destination=tmp_path / "different-seed"
    )
    assert [record.model_input for record in _records(first)] == [
        record.model_input for record in _records(changed)
    ]
    assert [record.model_input for record in _records(first)] != [
        record.model_input for record in _records(different_seed)
    ]


@pytest.mark.parametrize("kind", ["tokenizer-random", "text-token-random", "empirical-random"])
def test_every_generation_route_is_worker_count_invariant(
    kind: str, monkeypatch, tmp_path: Path
):
    source = tmp_path / "source.jsonl"
    source.write_text(
        "".join(
            json.dumps(
                {
                    "id": f"row-{index}",
                    "messages": [{"role": "user", "content": f"t{index + 2}"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                    "token_name": "user-1",
                    "created": "2026-08-07T10:00:00+00:00",
                    "conversation_id": f"session-{index // 2}",
                    "sequence": index % 2,
                }
            )
            + "\n"
            for index in range(8)
        ),
        encoding="utf-8",
    )
    values = {
        "kind": kind,
        "input_kind": "completion",
        "count": 12,
        "input_tokens": {"distribution": "uniform", "min": 1, "max": 1},
        "requested_output_tokens": {"distribution": "constant", "value": 2},
        "session": {"turns": {"distribution": "constant", "value": 2}},
    }
    if kind == "empirical-random":
        values = {
            "kind": kind,
            "input_kind": "chat",
            "count": 12,
            "sample_limit": 8,
            "max_turns": 4,
        }
    config = DatasetPreparationConfig(
        path=None if kind == "tokenizer-random" else source,
        tokenizer=tmp_path / "tokenizer",
        unit_kind="session",
        work_dir=tmp_path / "work",
        generation=values,
    )
    preparer = CorpusEngine(tmp_path / "work")
    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.generation.os.cpu_count", lambda: 1
    )
    route, instance = _route(config)
    prepare = {
        "tokenizer-random": preparer.prepare_tokenizer_random,
        "text-token-random": preparer.prepare_text_token_random,
        "empirical-random": preparer.prepare_empirical_random,
    }[kind]
    first = prepare(
        route,
        tokenizer=ReversibleTokenizer(),
        global_seed=31,
        dataset_identity=instance.plugin,
        destination=tmp_path / "one-worker",
    )
    first_records = _records(first)
    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.generation.os.cpu_count", lambda: 4
    )
    second = prepare(
        route,
        tokenizer=ReversibleTokenizer(),
        global_seed=31,
        dataset_identity=instance.plugin,
        destination=tmp_path / "many-workers",
    )
    assert first_records == _records(second)
