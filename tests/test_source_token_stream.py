from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.datasets.io.readers import DatasetReadError
from perf_benchmark.datasets.io.source_tokens import (
    SourceTokenStream,
    iter_scalar_text_values,
)
from perf_benchmark.datasets.io.synthetic_reader import SyntheticTokenReader
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder


class CharacterTokenizer:
    vocab_size = 256
    all_special_ids = []

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        assert add_special_tokens is False
        return [ord(character) for character in text]

    def decode(self, token_ids) -> str:
        return "".join(map(chr, token_ids))


def test_source_token_stream_projects_all_text_values_in_stable_source_order(
    tmp_path: Path,
) -> None:
    source = tmp_path / "dataset"
    source.mkdir()
    (source / "b.json").write_text(
        json.dumps({"answer": "gh", "metadata": {"note": "ij"}}),
        encoding="utf-8",
    )
    (source / "a.json").write_text(
        json.dumps(
            {
                "question": "ab",
                "answer": "cd",
                "metadata": {
                    "note": "ef",
                    "empty": None,
                    "image": {
                        "type": "image_url",
                        "image_url": {"url": "/private/image.png"},
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    stream = SourceTokenStream(source, CharacterTokenizer(), prohibited=())

    first = "".join(map(chr, stream.take(10)))
    cycled = "".join(map(chr, stream.take(4)))

    assert first == "abcdefghij"
    assert cycled == "abcd"
    assert "question" not in first
    assert "private" not in first


def test_scalar_projection_excludes_field_names_null_binary_and_media() -> None:
    value = {
        "field-name": "text",
        "none": None,
        "binary": b"secret",
        "number": 42,
        "media": {
            "type": "input_audio",
            "input_audio": {"data": "base64-secret", "format": "wav"},
        },
        "nested": ["tail"],
    }

    assert tuple(iter_scalar_text_values(value)) == ("text", "tail")


def test_source_token_stream_fails_when_dataset_has_no_usable_text(tmp_path: Path) -> None:
    source = tmp_path / "empty.json"
    source.write_text(json.dumps({"value": None, "count": 1}), encoding="utf-8")

    with pytest.raises(DatasetReadError, match="no usable text tokens"):
        SourceTokenStream(source, CharacterTokenizer(), prohibited=()).take(1)


def test_token_corpus_generation_uses_contiguous_windows_and_cycles_dataset(
    tmp_path: Path,
) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.json").write_text(json.dumps({"q": "ab", "a": "cd"}), encoding="utf-8")
    (corpus / "b.json").write_text(json.dumps({"q": "ef", "a": "gh"}), encoding="utf-8")
    manifest = tmp_path / "synthetic.json"
    manifest.write_text(
        json.dumps(
            {
                "count": 3,
                "seed": 2024,
                "input_tokens": {"distribution": "constant", "value": 4},
                "output_tokens": {"distribution": "constant", "value": 1},
                "shared_prefix_tokens": 0,
                "corpus": {"path": "corpus"},
                "tokenizer": {"model": "unused", "revision": "unused"},
            }
        ),
        encoding="utf-8",
    )

    rows = list(
        SyntheticTokenReader(loader=lambda *_args, **_kwargs: CharacterTokenizer()).read(
            manifest
        )
    )

    assert [row.value["messages"][0]["content"] for row in rows] == [
        "abcd",
        "efgh",
        "abcd",
    ]

    prepared = DatasetPipeline(
        SyntheticTokenReader(
            loader=lambda *_args, **_kwargs: CharacterTokenizer(),
            backend_version="test",
            tokenizer_fingerprint="sha256:tokenizer",
        ),
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    ).prepare(manifest, DatasetPrepareConfig(work_dir=tmp_path / "work"))

    assert prepared.manifest.source_provenance == {
        "kind": "generated-dataset",
        "generation_mode": "token-corpus",
        "generation_version": "2:test",
        "seed": 2024,
        "tokenizer_fingerprint": "sha256:tokenizer",
        "source_token_stream_version": "1",
    }
