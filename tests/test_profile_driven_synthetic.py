from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import DatasetReadError
from perf_benchmark.datasets.io.synthetic_reader import SyntheticTokenReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder


class ReversibleTokenizer:
    vocab_size = 128
    all_special_ids = [0, 1]

    def decode(self, token_ids) -> str:
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        return [int(value[1:]) for value in text.split()]


def _profile(tmp_path: Path, *, fingerprint: str = "") -> Path:
    path = tmp_path / "profile.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": {"uri": "source.jsonl", "hash": "source-hash"},
                "tokenizer": {
                    "name": "test",
                    "version": "1",
                    "fingerprint": fingerprint,
                },
                "distributions": {
                    "input_tokens": {
                        "distribution": "empirical",
                        "values": [{"value": 5, "weight": 1}],
                    },
                    "output_tokens": {
                        "distribution": "empirical",
                        "values": [{"value": 2, "weight": 1}],
                    },
                },
                "conversation_shapes": [
                    {
                        "weight": 1,
                        "shape": {
                            "system_prompt_tokens": 2,
                            "turns": [
                                {
                                    "input_tokens": 5,
                                    "output_tokens": 2,
                                    "added_input_tokens": 3,
                                },
                                {
                                    "input_tokens": 10,
                                    "output_tokens": 4,
                                    "added_input_tokens": 2,
                                },
                            ],
                        },
                    }
                ],
                "sample_counts": {},
            }
        ),
        encoding="utf-8",
    )
    return path


def _manifest(tmp_path: Path, **overrides) -> Path:
    value = {
        "count": 2,
        "seed": 2024,
        "profile": {"path": "profile.json"},
        "conversations": {"source": "profile", "context": "recorded"},
        "tokenizer": {"model": "test", "revision": "local"},
        **overrides,
    }
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_profile_driven_conversations_preserve_shape_and_are_deterministic(
    tmp_path: Path,
) -> None:
    _profile(tmp_path)
    source = _manifest(tmp_path)

    def loader(*_args, **_kwargs):
        return ReversibleTokenizer()

    first = list(SyntheticTokenReader(loader=loader).read(source))
    second = list(SyntheticTokenReader(loader=loader).read(source))

    assert [row.value for row in first] == [row.value for row in second]
    assert len(first) == 4
    assert [row.value["usage"]["prompt_tokens"] for row in first[:2]] == [5, 10]
    assert [message["role"] for message in first[1].value["messages"]] == [
        "system",
        "user",
        "assistant",
        "user",
    ]


def test_explicit_distributions_override_profile_conversation_lengths(tmp_path: Path) -> None:
    _profile(tmp_path)
    source = _manifest(
        tmp_path,
        count=1,
        output_tokens={"distribution": "constant", "value": 7},
        conversations={
            "source": "profile",
            "context": "recorded",
            "next_turn_added_tokens": {"distribution": "constant", "value": 6},
        },
    )

    rows = list(
        SyntheticTokenReader(loader=lambda *_args, **_kwargs: ReversibleTokenizer()).read(source)
    )

    assert [row.value["usage"]["completion_tokens"] for row in rows] == [7, 7]
    assert len(rows[1].value["messages"][-1]["content"].split()) == 6


def test_profile_file_and_local_tokenizer_are_cache_dependencies(tmp_path: Path) -> None:
    profile = _profile(tmp_path, fingerprint="expected")
    source = _manifest(tmp_path)

    reader = SyntheticTokenReader(
        tokenizer_path=tmp_path / "tokenizer",
        tokenizer_fingerprint="different",
        loader=lambda *_args, **_kwargs: ReversibleTokenizer(),
    )

    assert reader.source_dependencies(source) == (profile.resolve(),)
    with pytest.raises(DatasetReadError, match="fingerprint"):
        list(reader.read(source))


def test_profile_content_changes_prepared_cache_key(tmp_path: Path) -> None:
    profile = _profile(tmp_path)
    source = _manifest(tmp_path)

    def loader(*_args, **_kwargs):
        return ReversibleTokenizer()

    pipeline = DatasetPipeline(
        SyntheticTokenReader(loader=loader),
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    )
    config = DatasetPrepareConfig(work_dir=tmp_path / "work")
    first = pipeline.prepare(source, config)
    payload = json.loads(profile.read_text(encoding="utf-8"))
    payload["conversation_shapes"][0]["shape"]["turns"][0]["output_tokens"] = 3
    profile.write_text(json.dumps(payload), encoding="utf-8")
    second = pipeline.prepare(source, config)

    assert first.snapshot_id != second.snapshot_id


def test_generic_conversation_supports_system_and_next_turn_distributions(
    tmp_path: Path,
) -> None:
    source = _manifest(
        tmp_path,
        profile=None,
        count=1,
        input_tokens={"distribution": "constant", "value": 4},
        output_tokens={"distribution": "constant", "value": 2},
        system_prompt_tokens={"distribution": "constant", "value": 3},
        conversations={
            "turns": {"distribution": "constant", "value": 2},
            "context": "recorded",
            "next_turn_added_tokens": {"distribution": "constant", "value": 5},
        },
    )

    rows = list(
        SyntheticTokenReader(loader=lambda *_args, **_kwargs: ReversibleTokenizer()).read(source)
    )

    assert [message["role"] for message in rows[0].value["messages"]] == ["system", "user"]
    assert [message["role"] for message in rows[1].value["messages"]] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert len(rows[1].value["messages"][-1]["content"].split()) == 5
