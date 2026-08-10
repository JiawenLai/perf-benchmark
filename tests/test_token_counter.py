from __future__ import annotations

from pathlib import Path

from perf_benchmark.config import (
    DatasetConfig,
    LocalTokenizerConfig,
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
        resource_identity="local:local/model",
        loader=load,
        backend_version="test-version",
    )

    assert calls == []
    assert counter.count("one two three") == 3
    assert counter.count("four five") == 2
    assert calls == [("local/model", True, True)]
    assert counter.name == "transformers-local:local/model"
    assert counter.resource_identity == "local:local/model"
    assert counter.version == "3:test-version:trust-remote-code"


def test_tokenizer_config_is_explicit_and_typed(
    tmp_path: Path,
) -> None:
    dataset = DatasetConfig.model_validate(
        {
            "path": tmp_path / "data.jsonl",
            "work_dir": tmp_path / "work",
            "profile": "gsm8k",
            "tokenizer": {
                "path": tmp_path / "tokenizer",
                "trust_remote_code": False,
            },
        }
    )

    assert isinstance(dataset.tokenizer, LocalTokenizerConfig)
    assert dataset.tokenizer.path == (tmp_path / "tokenizer")
    assert dataset.tokenizer.trust_remote_code is False
