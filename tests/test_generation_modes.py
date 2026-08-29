from __future__ import annotations

from support import compile_preparation_dataset, dataset_plugin

from pathlib import Path
import json

from tokenizers import AddedToken, Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
)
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
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction


class ReversibleTokenizer:
    vocab_size = 256
    all_special_ids = [0, 1]

    def decode(self, token_ids) -> str:
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        if text.startswith("t"):
            return [int(value[1:]) for value in text.split()]
        return [ord(character) for character in text]


def _write_reversible_tokenizer(path: Path) -> None:
    path.mkdir()
    tokenizer = Tokenizer(
        WordLevel(
            {"[UNK]": 0, "[PAD]": 1, **{f"t{value}": value for value in range(2, 64)}},
            unk_token="[UNK]",
        )
    )
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.add_special_tokens(
        [AddedToken("[UNK]", special=True), AddedToken("[PAD]", special=True)]
    )
    tokenizer.save(str(path / "tokenizer.json"))


def test_tokenizer_random_prepares_without_dataset_path(tmp_path: Path) -> None:
    tokenizer = tmp_path / "tokenizer"
    _write_reversible_tokenizer(tokenizer)
    dataset = DatasetConfig(
        generation={
            "kind": "tokenizer-random",
            "input_kind": "chat",
            "count": 5,
            "input_tokens": {"distribution": "constant", "value": 4},
            "requested_output_tokens": {"distribution": "constant", "value": 2},
        },
        tokenizer={"path": tokenizer},
        work_dir=tmp_path / "work",
    )

    workload = FixedConcurrencyConfig(concurrency=1)
    instance = compile_preparation_dataset("generated-dataset", dataset)
    with PreparedDatasetScope.acquire(
        instance.provider.config,
        workload,
        global_seed=17,
        route=resolve_dataset_preparation_route(instance.provider, workload),
        dataset_identity=instance.manifest(),
    ) as prepared:
        assert prepared.facts.unit_count == 5
        assert prepared.facts.diagnostics.generation_mode == "tokenizer-random"


def test_tokenizer_random_session_turn_counts_derive_from_each_seeded_unit(tmp_path: Path) -> None:
    config = DatasetPreparationConfig(
        tokenizer=tmp_path / "tokenizer",
        unit_kind="session",
        work_dir=tmp_path / "work",
        generation={
            "kind": "tokenizer-random",
            "input_kind": "chat",
            "count": 20,
            "input_tokens": {"distribution": "constant", "value": 2},
            "requested_output_tokens": {"distribution": "constant", "value": 2},
            "session": {"turns": {"distribution": "uniform", "min": 1, "max": 4}},
        },
    )
    instance = compile_preparation_dataset("generated-dataset", config)
    route = resolve_preparation_route(
        derive_preparation_intent(config),
        dataset_provider=instance.provider,
    )

    prepared = CorpusEngine(config.work_dir).prepare_tokenizer_random(
        route,
        tokenizer=ReversibleTokenizer(),
        global_seed=17,
        dataset_identity=f"{instance.plugin}@{instance.version}",
    )
    candidates = tuple(
        PreparedDatasetStore.open_candidates(prepared, WorkloadConstruction(WorkloadView.SESSION))
    )

    assert len(candidates) == 20
    assert len({candidate.turn_count for candidate in candidates}) > 1
    assert all(candidate.candidate_id.startswith("generated-session-") for candidate in candidates)


def test_text_token_random_emits_complete_generated_sessions(tmp_path: Path) -> None:
    source = tmp_path / "source.jsonl"
    source.write_text(
        json.dumps(
            {
                "id": "source",
                "messages": [{"role": "user", "content": "t2 t3 t4 t5"}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2},
                "token_name": "user-1",
                "created": "2026-08-07T10:00:00+00:00",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    config = DatasetPreparationConfig(
        path=source,
        tokenizer=tmp_path / "tokenizer",
        unit_kind="session",
        work_dir=tmp_path / "work",
        generation={
            "kind": "text-token-random",
            "input_kind": "chat",
            "count": 3,
            "input_tokens": {"distribution": "constant", "value": 2},
            "requested_output_tokens": {"distribution": "constant", "value": 1},
            "session": {"turns": {"distribution": "constant", "value": 2}},
        },
    )
    instance = compile_preparation_dataset("openai-messages-dataset", config)
    route = resolve_preparation_route(
        derive_preparation_intent(config),
        dataset_provider=instance.provider,
    )

    prepared = CorpusEngine(config.work_dir).prepare_text_token_random(
        route,
        tokenizer=ReversibleTokenizer(),
        global_seed=19,
        dataset_identity=f"{instance.plugin}@{instance.version}",
    )
    candidates = tuple(
        PreparedDatasetStore.open_candidates(prepared, WorkloadConstruction(WorkloadView.SESSION))
    )
    records = tuple(PreparedDatasetStore.open_records(prepared))

    assert [candidate.turn_count for candidate in candidates] == [2, 2, 2]
    assert all(record.generated_session for record in records)
    assert [record.turn_ordinal for record in records[:2]] == [0, 1]
