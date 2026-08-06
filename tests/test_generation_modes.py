from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.config import (
    DatasetConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
)


class ReversibleTokenizer:
    vocab_size = 256
    all_special_ids = [0, 1]

    def decode(self, token_ids) -> str:
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        if text.startswith("t"):
            return [int(value[1:]) for value in text.split()]
        return [ord(character) for character in text]


def _patch_tokenizer(monkeypatch) -> None:
    monkeypatch.setattr(
        "perf_benchmark.datasets.io.synthetic_reader._synthetic_tokenizer_loader",
        lambda: (lambda *_args, **_kwargs: ReversibleTokenizer()),
    )


def test_explicit_generation_prepares_without_dataset_path(
    tmp_path: Path, monkeypatch
) -> None:
    _patch_tokenizer(monkeypatch)
    tokenizer = tmp_path / "tokenizer"
    tokenizer.mkdir()
    dataset = DatasetConfig(
        path=None,
        generation={
            "kind": "explicit-synthetic",
            "count": 5,
            "seed": 17,
            "input_tokens": {"distribution": "constant", "value": 4},
            "output_tokens": {"distribution": "constant", "value": 2},
        },
        normalizer={"kind": "openai-messages"},
        tokenizer={"path": tokenizer, "fingerprint": "test"},
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.unit_count == 5
        assert prepared.manifest.source_provenance["generation_mode"] == "explicit-synthetic"


def test_empirical_generation_learns_bounded_correlated_sessions(
    tmp_path: Path, monkeypatch
) -> None:
    _patch_tokenizer(monkeypatch)
    source = tmp_path / "source.jsonl"
    rows = [
        {
            "id": "a-1",
            "conversation_id": "a",
            "messages": [{"role": "user", "content": "a"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        },
        {
            "id": "a-2",
            "conversation_id": "a",
            "messages": [{"role": "user", "content": "bb"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 4},
        },
        {
            "id": "b-1",
            "conversation_id": "b",
            "messages": [{"role": "user", "content": "ccc"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 6},
        },
    ]
    source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    tokenizer = tmp_path / "tokenizer"
    tokenizer.mkdir()
    dataset = DatasetConfig(
        path=source,
        generation={
            "kind": "empirical",
            "count": 4,
            "seed": 2024,
            "sample_limit": 2,
            "max_turns": 8,
        },
        normalizer={"kind": "openai-messages"},
        tokenizer={"path": tokenizer, "fingerprint": "test"},
        work_dir=tmp_path / "work",
        cache_policy="run-scoped",
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
    )

    with PreparedDatasetScope.acquire(dataset, workload) as prepared:
        provenance = prepared.manifest.source_provenance
        with sqlite3.connect(prepared.store_uri) as connection:
            correlated_lengths = set(
                connection.execute(
                    "SELECT input_tokens, output_tokens FROM workload_turns"
                )
            )
            first_turns = list(
                connection.execute(
                    "SELECT unit_id, ordinal, input_tokens, output_tokens, request_json "
                    "FROM workload_turns ORDER BY unit_id, ordinal"
                )
            )
        first_source_hash = prepared.manifest.source_hash
        assert prepared.manifest.unit_count == 4
        assert 4 <= prepared.manifest.normalized_count <= 8
        assert provenance["generation_mode"] == "empirical"
        assert provenance["sampled_sessions"] <= 2
        assert provenance["source_sessions"] == 2
        assert provenance["max_sampled_turns"] <= 8
        assert prepared.manifest.diagnostics.generation_mode == "empirical"
        assert prepared.manifest.diagnostics.generation_source_sessions == 2
        assert prepared.manifest.diagnostics.generation_sampled_sessions <= 2
        assert correlated_lengths <= {(3, 2), (5, 4), (7, 6)}
        assert correlated_lengths

    with PreparedDatasetScope.acquire(dataset, workload) as repeated:
        with sqlite3.connect(repeated.store_uri) as connection:
            repeated_turns = list(
                connection.execute(
                    "SELECT unit_id, ordinal, input_tokens, output_tokens, request_json "
                    "FROM workload_turns ORDER BY unit_id, ordinal"
                )
            )
        assert repeated.manifest.source_hash == first_source_hash
        assert repeated_turns == first_turns
