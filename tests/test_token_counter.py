from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from perf_benchmark.config import (
    DatasetConfig,
    LocalTokenizerConfig,
)
from perf_benchmark.datasets.tokenization.counter import TokenizersTokenCounter


def _write_tokenizer(path: Path) -> Path:
    path.mkdir(parents=True)
    tokenizer = Tokenizer(
        WordLevel(
            {"[UNK]": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5},
            unk_token="[UNK]",
        )
    )
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.save(str(path / "tokenizer.json"))
    return path


def test_tokenizers_counter_loads_local_tokenizer_and_counts_without_special_tokens(
    tmp_path: Path,
) -> None:
    tokenizer_path = _write_tokenizer(tmp_path / "tokenizer")
    counter = TokenizersTokenCounter(
        tokenizer_path,
        resource_identity=f"local:{tokenizer_path}",
        backend_version="test-version",
    )

    assert counter.count("one two three") == 3
    assert counter.count("four five") == 2
    assert counter.name == f"tokenizers-local:{tokenizer_path}"
    assert counter.resource_identity == f"local:{tokenizer_path}"
    assert counter.version == "1:test-version"


def test_tokenizer_config_rejects_transformers_remote_code_setting(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="trust_remote_code"):
        DatasetConfig.model_validate(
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


def test_tokenizer_config_is_explicit_and_typed(tmp_path: Path) -> None:
    dataset = DatasetConfig.model_validate(
        {
            "path": tmp_path / "data.jsonl",
            "work_dir": tmp_path / "work",
            "profile": "gsm8k",
            "tokenizer": {
                "path": tmp_path / "tokenizer",
            },
        }
    )

    assert isinstance(dataset.tokenizer, LocalTokenizerConfig)
    assert dataset.tokenizer.path == (tmp_path / "tokenizer")
