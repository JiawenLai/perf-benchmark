from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.config import DatasetConfig, HuggingFaceTokenizerConfig
from perf_benchmark.datasets.tokenizers import HuggingFaceTokenCounter


class FakeTokenizer:
    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        assert add_special_tokens is False
        return list(range(len(text.split())))


def test_huggingface_counter_loads_once_and_counts_without_special_tokens() -> None:
    calls: list[tuple[str, bool]] = []

    def load(model: str, *, trust_remote_code: bool):
        calls.append((model, trust_remote_code))
        return FakeTokenizer()

    counter = HuggingFaceTokenCounter(
        "local/model",
        trust_remote_code=True,
        loader=load,
        backend_version="test-version",
    )

    assert counter.count("one two three") == 3
    assert counter.count("four five") == 2
    assert calls == [("local/model", True)]
    assert counter.name == "huggingface:local/model"
    assert counter.version == "1:test-version:trust-remote-code"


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
                "kind": "huggingface",
                "model": "local/model",
                "trust_remote_code": False,
            },
        }
    )

    assert isinstance(dataset.tokenizer, HuggingFaceTokenizerConfig)
    with pytest.raises(ValidationError, match="tokenizer"):
        DatasetConfig(
            path=tmp_path / "openai.jsonl",
            work_dir=tmp_path / "other-work",
            adapter="openai-messages",
            tokenizer=HuggingFaceTokenizerConfig(model="local/model"),
        )
