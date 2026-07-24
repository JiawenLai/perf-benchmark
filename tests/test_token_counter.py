from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.application.components import build_component_graph
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    LocalTokenizerConfig,
    OutputConfig,
    TargetConfig,
)
from perf_benchmark.datasets.tokenization.counter import TransformersTokenCounter


class FakeTokenizer:
    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        assert add_special_tokens is False
        return list(range(len(text.split())))


def test_transformers_counter_loads_once_and_counts_without_special_tokens() -> None:
    calls: list[tuple[str, bool, bool]] = []

    def load(path: str, *, trust_remote_code: bool, local_files_only: bool):
        calls.append((path, trust_remote_code, local_files_only))
        return FakeTokenizer()

    counter = TransformersTokenCounter(
        "local/model",
        trust_remote_code=True,
        fingerprint="sha256",
        loader=load,
        backend_version="test-version",
    )

    assert counter.count("one two three") == 3
    assert counter.count("four five") == 2
    assert calls == [("local/model", True, True)]
    assert counter.name == "transformers-local:local/model"
    assert counter.version == "2:test-version:trust-remote-code:sha256"


def test_tokenizer_config_is_explicit_and_limited_to_mapped_recipes(
    tmp_path: Path,
) -> None:
    dataset = DatasetConfig.model_validate(
        {
            "path": tmp_path / "data.jsonl",
            "work_dir": tmp_path / "work",
            "adapter": "mapped-chat",
            "recipe": "gsm8k",
            "tokenizer": {
                "kind": "local",
                "path": tmp_path / "tokenizer",
                "trust_remote_code": False,
            },
        }
    )

    assert isinstance(dataset.tokenizer, LocalTokenizerConfig)
    source = tmp_path / "openai.jsonl"
    source.touch()
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            work_dir=tmp_path / "other-work",
            adapter="openai-messages",
            tokenizer=LocalTokenizerConfig(path=tmp_path / "tokenizer"),
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        output=OutputConfig(result_db=tmp_path / "results.db"),
    )

    with pytest.raises(ValueError, match="tokenizer"):
        build_component_graph(config)
