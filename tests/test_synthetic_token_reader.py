from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application.dataset_assembly import resolve_dataset_assembly_plan
from perf_benchmark.datasets.pipeline.composition import build_dataset_components
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import DatasetReadError
from perf_benchmark.datasets.io.synthetic_reader import SyntheticTokenReader


class FakeTokenizer:
    vocab_size = 32
    all_special_ids = [0, 1]

    def decode(self, token_ids) -> str:
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        assert add_special_tokens is False
        return [int(value.removeprefix("t")) for value in text.split()]


class CollapsingTokenizer(FakeTokenizer):
    def decode(self, token_ids) -> str:
        return "collapsed"

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        return [2]


class CorpusTokenizer(FakeTokenizer):
    vocab_size = 10_000
    all_special_ids = []

    def __init__(self) -> None:
        self.max_encoded_chars = 0

    def decode(self, token_ids) -> str:
        return "".join(chr(value) for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        self.max_encoded_chars = max(self.max_encoded_chars, len(text))
        return [ord(character) for character in text if not character.isspace()]


def _manifest(tmp_path: Path, **overrides) -> Path:
    data = {
        "count": 5,
        "seed": 2024,
        "input_tokens": {"min": 4, "max": 6},
        "output_tokens": {"min": 2, "max": 3},
        "shared_prefix_tokens": 2,
        "tokenizer": {
            "model": "local/model",
            "revision": "0123456789abcdef",
            "trust_remote_code": False,
        },
        **overrides,
    }
    source = tmp_path / "synthetic.json"
    source.write_text(json.dumps(data), encoding="utf-8")
    return source


def test_synthetic_reader_generates_exact_token_lengths_incrementally(
    tmp_path: Path,
) -> None:
    calls = []

    def loader(model, **options):
        calls.append((model, options))
        return FakeTokenizer()

    reader = SyntheticTokenReader(loader=loader, backend_version="test")
    records = iter(reader.read(_manifest(tmp_path)))
    first = next(records)

    encoded = FakeTokenizer().encode(
        first.value["messages"][0]["content"], add_special_tokens=False
    )
    assert len(encoded) == first.value["usage"]["prompt_tokens"]
    assert 4 <= len(encoded) <= 6
    assert 2 <= first.value["usage"]["completion_tokens"] <= 3
    assert reader.generated_count == 1
    assert calls == [
        (
            "local/model",
            {
                "revision": "0123456789abcdef",
                "trust_remote_code": False,
            },
        )
    ]
    assert len(list(records)) == 4


def test_synthetic_reader_is_deterministic_for_seed(tmp_path: Path) -> None:
    source = _manifest(tmp_path)

    def loader(*_args, **_kwargs):
        return FakeTokenizer()

    first = list(SyntheticTokenReader(loader=loader).read(source))
    second = list(SyntheticTokenReader(loader=loader).read(source))

    assert [record.value for record in first] == [record.value for record in second]


def test_synthetic_reader_rotates_a_bounded_prefix_pool(tmp_path: Path) -> None:
    source = _manifest(
        tmp_path,
        count=4,
        shared_prefix_count=2,
        input_tokens={"distribution": "constant", "value": 4},
    )
    rows = list(SyntheticTokenReader(loader=lambda *_args, **_kwargs: FakeTokenizer()).read(source))
    prompts = [row.value["messages"][0]["content"].split()[:2] for row in rows]

    assert prompts[0] == prompts[2]
    assert prompts[1] == prompts[3]
    assert prompts[0] != prompts[1]


def test_synthetic_reader_reports_actual_length_after_retry_exhaustion(
    tmp_path: Path,
) -> None:
    source = _manifest(
        tmp_path,
        count=1,
        input_tokens={"min": 4, "max": 4},
        shared_prefix_tokens=0,
    )

    record = next(
        SyntheticTokenReader(loader=lambda *args, **kwargs: CollapsingTokenizer()).read(source)
    )

    prompt = record.value["messages"][0]["content"]
    actual = len(CollapsingTokenizer().encode(prompt, add_special_tokens=False))
    assert actual == 1
    assert record.value["usage"]["prompt_tokens"] == actual


def test_synthetic_reader_rejects_prefix_longer_than_minimum_input(
    tmp_path: Path,
) -> None:
    source = _manifest(tmp_path, shared_prefix_tokens=5)

    with pytest.raises(DatasetReadError, match="shared_prefix_tokens"):
        list(SyntheticTokenReader(loader=lambda *a, **k: FakeTokenizer()).read(source))


def test_synthetic_rows_run_through_disk_backed_pipeline(tmp_path: Path) -> None:
    source = _manifest(tmp_path, count=7)
    prepared = DatasetPipeline(
        SyntheticTokenReader(loader=lambda *args, **kwargs: FakeTokenizer()),
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    ).prepare(
        source,
        DatasetPrepareConfig(work_dir=tmp_path / "work"),
    )

    assert prepared.manifest.raw_count == prepared.manifest.unit_count == 7


def test_synthetic_format_is_routed_by_application(tmp_path: Path) -> None:
    config = DatasetConfig(
        generation={
            "kind": "explicit-synthetic",
            "count": 1,
            "input_tokens": {"distribution": "constant", "value": 8},
            "output_tokens": {"distribution": "constant", "value": 8},
        },
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )
    workload = FixedConcurrencyConfig(concurrency=1)

    assert isinstance(
        build_dataset_components(resolve_dataset_assembly_plan(config, workload)).reader,
        SyntheticTokenReader,
    )


def test_synthetic_reader_streams_corpus_windows_with_custom_lengths(
    tmp_path: Path,
) -> None:
    corpus = tmp_path / "corpus.txt"
    with corpus.open("w", encoding="utf-8") as stream:
        for _ in range(64):
            stream.write("abcdefghijklmnopqrstuvwxyz" * 4096)
    tokenizer = CorpusTokenizer()
    source = _manifest(
        tmp_path,
        count=20,
        shared_prefix_tokens=0,
        corpus={"path": "corpus.txt", "chunk_chars": 64 * 1024},
        input_tokens={
            "distribution": "custom",
            "values": [
                {"value": 3, "weight": 1},
                {"value": 7, "weight": 2},
            ],
        },
        output_tokens={"distribution": "constant", "value": 2},
    )

    records = list(SyntheticTokenReader(loader=lambda *_a, **_k: tokenizer).read(source))

    input_lengths = {row.value["usage"]["prompt_tokens"] for row in records}
    assert input_lengths == {3, 7}
    assert {row.value["usage"]["completion_tokens"] for row in records} == {2}
    assert tokenizer.max_encoded_chars <= 64 * 1024


def test_corpus_content_participates_in_prepared_cache_key(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus.txt"
    corpus.write_text("first corpus", encoding="utf-8")
    source = _manifest(
        tmp_path,
        count=1,
        shared_prefix_tokens=0,
        corpus={"path": "corpus.txt"},
    )
    pipeline = DatasetPipeline(
        SyntheticTokenReader(loader=lambda *_a, **_k: CorpusTokenizer()),
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    )
    config = DatasetPrepareConfig(work_dir=tmp_path / "work")

    first = pipeline.prepare(source, config)
    corpus.write_text("changed corpus", encoding="utf-8")
    second = pipeline.prepare(source, config)

    assert first.snapshot_id != second.snapshot_id
