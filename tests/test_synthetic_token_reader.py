from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application import _build_reader
from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.builders import IndependentRequestBuilder
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.readers import DatasetReadError, SyntheticTokenReader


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
    loader = lambda *args, **kwargs: FakeTokenizer()

    first = list(SyntheticTokenReader(loader=loader).read(source))
    second = list(SyntheticTokenReader(loader=loader).read(source))

    assert [record.value for record in first] == [record.value for record in second]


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
        SyntheticTokenReader(
            loader=lambda *args, **kwargs: CollapsingTokenizer()
        ).read(source)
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
        path=tmp_path / "synthetic.json",
        format="synthetic-token",
        work_dir=tmp_path / "work",
    )

    assert isinstance(
        _build_reader(config.format, batch_rows=config.ingest_batch_rows),
        SyntheticTokenReader,
    )
