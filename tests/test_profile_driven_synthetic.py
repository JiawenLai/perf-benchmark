from __future__ import annotations

from perf_benchmark.datasets.io.readers import DatasetReadError
from perf_benchmark.datasets.io.synthetic_reader import SyntheticTokenReader
import json
from pathlib import Path

import pytest


class ReversibleTokenizer:
    vocab_size = 128
    all_special_ids = [0, 1]

    def decode(self, token_ids) -> str:
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        return [int(value[1:]) for value in text.split()]


def _manifest(tmp_path: Path, **overrides) -> Path:
    value = {
        "count": 1,
        "seed": 2024,
        "input_tokens": {"distribution": "constant", "value": 4},
        "output_tokens": {"distribution": "constant", "value": 2},
        "tokenizer": {"model": "test", "revision": "local"},
        **overrides,
    }
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_synthetic_profile_reference_is_rejected(tmp_path: Path) -> None:
    source = _manifest(tmp_path, profile={"path": "profile.json"})
    reader = SyntheticTokenReader(loader=lambda *_args, **_kwargs: ReversibleTokenizer())

    with pytest.raises(DatasetReadError, match="profiles are not supported"):
        reader.source_dependencies(source)
    with pytest.raises(DatasetReadError, match="profiles are not supported"):
        list(reader.read(source))


def test_profile_conversation_source_is_rejected(tmp_path: Path) -> None:
    source = _manifest(
        tmp_path,
        conversations={
            "source": "profile",
            "turns": {"distribution": "constant", "value": 2},
        },
    )

    with pytest.raises(DatasetReadError, match="profiles are not supported"):
        list(
            SyntheticTokenReader(
                loader=lambda *_args, **_kwargs: ReversibleTokenizer()
            ).read(source)
        )


def test_generic_conversation_supports_system_and_next_turn_distributions(
    tmp_path: Path,
) -> None:
    source = _manifest(
        tmp_path,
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
