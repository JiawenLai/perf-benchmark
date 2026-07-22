from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.generation.profile import (
    build_generation_profile,
    load_generation_profile,
    profile_fingerprint,
)


class WordCounter:
    name = "test-counter"
    version = "1"
    fingerprint = "tokenizer-sha256"

    def count(self, text: str) -> int:
        return len(text.split())


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row))
            stream.write("\n")


def _prepare(tmp_path: Path, rows: list[dict], builder):
    source = tmp_path / "source.jsonl"
    _write_jsonl(source, rows)
    return DatasetPipeline(
        JsonlReader(),
        OpenAIMessagesNormalizer(),
        builder,
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work"))


def test_independent_profile_does_not_invent_conversation_shapes(tmp_path: Path) -> None:
    prepared = _prepare(
        tmp_path,
        [
            {
                "id": "one",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
            {
                "id": "two",
                "messages": [{"role": "user", "content": "world"}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 4},
            },
        ],
        IndependentRequestBuilder(),
    )

    output = build_generation_profile(
        prepared.store_uri,
        tmp_path / "profile.json",
        source=prepared.manifest.source_uri,
        source_hash=prepared.manifest.source_hash,
    )
    profile = load_generation_profile(output)

    assert profile["conversation_shapes"] == []
    assert set(profile["distributions"]) == {"input_tokens", "output_tokens"}
    assert profile["sample_counts"]["input_tokens"] == 2
    assert profile["sample_counts"]["turns"] == 0


def test_conversation_profile_preserves_joint_turn_shape(tmp_path: Path) -> None:
    prepared = _prepare(
        tmp_path,
        [
            {
                "id": "turn-1",
                "conversation_id": "conversation-a",
                "sequence": 0,
                "created": 1,
                "messages": [
                    {"role": "system", "content": "be very helpful"},
                    {"role": "user", "content": "first question"},
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3},
            },
            {
                "id": "turn-2",
                "conversation_id": "conversation-a",
                "sequence": 1,
                "created": 2,
                "messages": [
                    {"role": "system", "content": "be very helpful"},
                    {"role": "user", "content": "first question"},
                    {"role": "assistant", "content": "first answer"},
                    {"role": "user", "content": "second longer question"},
                ],
                "usage": {"prompt_tokens": 18, "completion_tokens": 4},
            },
        ],
        ConversationTraceBuilder(),
    )

    output = build_generation_profile(
        prepared.store_uri,
        tmp_path / "conversation-profile.json",
        source=prepared.manifest.source_uri,
        source_hash=prepared.manifest.source_hash,
        tokenizer_counter=WordCounter(),
    )
    profile = load_generation_profile(output)
    shape = profile["conversation_shapes"][0]["shape"]

    assert profile["tokenizer"]["fingerprint"] == "tokenizer-sha256"
    assert shape["system_prompt_tokens"] == 3
    assert [turn["input_tokens"] for turn in shape["turns"]] == [10, 18]
    assert [turn["output_tokens"] for turn in shape["turns"]] == [3, 4]
    assert [turn["added_input_tokens"] for turn in shape["turns"]] == [2, 3]
    assert profile["sample_counts"]["turns"] == 1
    assert profile_fingerprint(profile) == profile_fingerprint(load_generation_profile(output))


def test_generation_profile_rejects_invalid_shape(tmp_path: Path) -> None:
    path = tmp_path / "invalid-profile.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "distributions": {},
                "conversation_shapes": [{"weight": 0, "shape": {"turns": []}}],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="weight"):
        load_generation_profile(path)
