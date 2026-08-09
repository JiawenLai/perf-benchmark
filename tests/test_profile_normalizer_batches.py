from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.datasets.batches import NORMALIZED_SCHEMA, raw_json_batch
from perf_benchmark.datasets.recipes import DATASET_RECIPES, MappedDatasetNormalizer
from perf_benchmark.datasets.recipes.conversation import ConversationTurnNormalizer
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.dataset_preparation import (
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
from perf_benchmark.config import DatasetConfig
from perf_benchmark.scheduling.models import FixedConcurrencyConfig


def test_mapped_profile_accepts_raw_arrow_batch() -> None:
    normalizer = MappedDatasetNormalizer(DATASET_RECIPES["gsm8k"])
    batch = raw_json_batch(
        ["gsm8k.jsonl:1"],
        [json.dumps({"id": "gsm-1", "question": "2+2?", "answer": "4"})],
    )

    normalized = normalizer.normalize_batch(batch)

    assert normalized.schema == NORMALIZED_SCHEMA
    assert normalized.column("source_request_id")[0].as_py() == "gsm-1"
    assert "2+2?" in normalized.column("request_json")[0].as_py()


def test_conversation_profile_accepts_turn_arrow_batch() -> None:
    normalizer = ConversationTurnNormalizer("sharegpt-multi")
    batch = raw_json_batch(
        ["sharegpt.jsonl:1#turn-1"],
        [
            json.dumps(
                {
                    "id": "conversation-1:1",
                    "conversation_id": "conversation-1",
                    "sequence": 1,
                    "messages": [
                        {"role": "user", "content": "first"},
                        {"role": "assistant", "content": "answer"},
                        {"role": "user", "content": "second"},
                    ],
                }
            )
        ],
    )

    normalized = normalizer.normalize_batch(batch)

    assert normalized.schema == NORMALIZED_SCHEMA
    assert normalized.column("conversation_key")[0].as_py() == "conversation-1"
    assert normalized.column("stable_sequence")[0].as_py() == 1


def test_mapped_profile_prepared_lifecycle_publishes_arrow_batch(tmp_path: Path) -> None:
    source = tmp_path / "gsm8k.jsonl"
    source.write_text(
        json.dumps({"id": "gsm-1", "question": "2+2?", "answer": "4"}) + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="gsm8k",
        work_dir=tmp_path / "prepared",
    )

    workload = FixedConcurrencyConfig(concurrency=1)
    binding = resolve_dataset_profile_binding(dataset)
    with PreparedDatasetScope.acquire(
        dataset,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
    ) as prepared:
        assert prepared.manifest.diagnostics.data_plane == "canonical-parquet"
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.normalized_count == 1
