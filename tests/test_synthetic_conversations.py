from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.datasets.builders import ConversationTraceBuilder
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.readers import SyntheticTokenReader


class ReversibleTokenizer:
    vocab_size = 128
    all_special_ids = [0, 1]

    def decode(self, token_ids) -> str:
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        return [int(value[1:]) for value in text.split()]


def _manifest(tmp_path: Path, *, context: str = "recorded") -> Path:
    source = tmp_path / f"synthetic-{context}.json"
    source.write_text(
        json.dumps(
            {
                "count": 4,
                "seed": 17,
                "input_tokens": {
                    "distribution": "custom",
                    "values": [
                        {"value": 3, "weight": 1},
                        {"value": 5, "weight": 1},
                    ],
                },
                "output_tokens": {"distribution": "constant", "value": 2},
                "shared_prefix_tokens": 1,
                "conversations": {
                    "turns": {
                        "distribution": "custom",
                        "values": [
                            {"value": 2, "weight": 1},
                            {"value": 3, "weight": 1},
                        ],
                    },
                    "context": context,
                    "think_time_ms": 250,
                },
                "tokenizer": {
                    "model": "local/model",
                    "revision": "revision",
                },
            }
        ),
        encoding="utf-8",
    )
    return source


def test_synthetic_conversations_are_incremental_deterministic_and_context_typed(
    tmp_path: Path,
) -> None:
    loader = lambda *_args, **_kwargs: ReversibleTokenizer()
    reader = SyntheticTokenReader(loader=loader)
    records = iter(reader.read(_manifest(tmp_path)))

    first = next(records)

    assert reader.generated_count == 1
    all_records = [first, *records]
    repeated = list(SyntheticTokenReader(loader=loader).read(_manifest(tmp_path)))
    assert [item.value for item in all_records] == [item.value for item in repeated]
    by_conversation: dict[str, list[dict]] = {}
    for record in all_records:
        by_conversation.setdefault(record.value["conversation_id"], []).append(
            record.value
        )
    assert len(by_conversation) == 4
    assert {len(turns) for turns in by_conversation.values()} <= {2, 3}
    turns = next(value for value in by_conversation.values() if len(value) >= 2)
    assert [item["role"] for item in turns[1]["messages"]] == [
        "user",
        "assistant",
        "user",
    ]
    assert turns[1]["created"] - turns[0]["completed"] == 0.25


def test_incremental_context_emits_only_current_user_turn(tmp_path: Path) -> None:
    rows = SyntheticTokenReader(
        loader=lambda *_args, **_kwargs: ReversibleTokenizer()
    ).read(_manifest(tmp_path, context="incremental"))

    assert all(
        [message["role"] for message in row.value["messages"]] == ["user"]
        for row in rows
    )


def test_synthetic_conversations_use_disk_backed_conversation_builder(
    tmp_path: Path,
) -> None:
    prepared = DatasetPipeline(
        SyntheticTokenReader(
            loader=lambda *_args, **_kwargs: ReversibleTokenizer()
        ),
        OpenAIMessagesNormalizer(),
        ConversationTraceBuilder(),
    ).prepare(
        _manifest(tmp_path),
        DatasetPrepareConfig(work_dir=tmp_path / "work"),
    )

    assert prepared.manifest.unit_count == 4
    assert 8 <= prepared.manifest.normalized_count <= 12
