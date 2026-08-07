from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application.components import build_component_graph
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    ResultsConfig,
    RecordedContextConfig,
    TargetConfig,
    ZeroThinkTimeConfig,
)
from perf_benchmark.datasets.recipes.conversation import ConversationTurnReader
from perf_benchmark.datasets.io.readers import JsonlReader


def _write_jsonl(path: Path, row: dict) -> Path:
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    return path


def test_mt_bench_expands_incremental_user_turns(tmp_path: Path) -> None:
    source = _write_jsonl(
        tmp_path / "mt-bench.jsonl",
        {"id": "mt-1", "prompt": ["question one", "question two"]},
    )

    records = list(
        ConversationTurnReader(JsonlReader(), recipe="mt-bench", context_mode="append-actual").read(
            source
        )
    )

    assert [record.value["messages"] for record in records] == [
        [{"role": "user", "content": "question one"}],
        [{"role": "user", "content": "question two"}],
    ]
    assert [record.value["answer"] for record in records] == [None, None]
    assert [record.value["id"] for record in records] == ["mt-1:0", "mt-1:1"]


def test_mt_bench_profile_is_compatible_with_session_workloads(
    tmp_path: Path,
) -> None:
    source = tmp_path / "mt.jsonl"
    source.touch()
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            profile="mt-bench",
            work_dir=tmp_path / "work",
        ),
        workload=FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time=ZeroThinkTimeConfig(),
            context=RecordedContextConfig(),
        ),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )

    assert build_component_graph(config).plugin("protocol-client").name == "openai-chat"


def test_loogle_recorded_context_builds_historical_snapshots(tmp_path: Path) -> None:
    source = _write_jsonl(
        tmp_path / "loogle.jsonl",
        {
            "id": "doc-1",
            "input": "long document",
            "qa_pairs": [
                {"Q": "first?", "A": "first answer"},
                {"Q": "second?", "A": "second answer"},
            ],
        },
    )

    records = list(
        ConversationTurnReader(JsonlReader(), recipe="loogle", context_mode="recorded").read(source)
    )

    assert records[0].value["messages"] == [
        {"role": "user", "content": "Input: long document Question: first?"}
    ]
    assert records[1].value["messages"] == [
        {"role": "user", "content": "Input: long document Question: first?"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second?"},
    ]


def test_loogle_shared_prefix_repeats_document_for_incremental_turns(
    tmp_path: Path,
) -> None:
    source = _write_jsonl(
        tmp_path / "loogle-string.jsonl",
        {
            "input": "document",
            "qa_pairs": "[{'Q': 'one?', 'A': 'a1'}, {'Q': 'two?', 'A': 'a2'}]",
        },
    )

    records = list(
        ConversationTurnReader(
            JsonlReader(),
            recipe="loogle",
            context_mode="append-actual",
            shared_prefix=True,
        ).read(source)
    )

    assert [record.value["messages"][0]["content"] for record in records] == [
        "Input: document Question: one?",
        "Input: document Question: two?",
    ]


def test_loogle_summary_record_uses_bounded_recorded_answer(tmp_path: Path) -> None:
    document = "x" * 1500
    source = _write_jsonl(
        tmp_path / "summary.jsonl",
        {"id": "summary", "input": document, "qa_pairs": "none"},
    )

    record = next(
        ConversationTurnReader(JsonlReader(), recipe="loogle", context_mode="recorded").read(source)
    )

    assert record.value["messages"][0]["content"].endswith("Question: Please summarize the input")
    assert record.value["answer"] == document[:1024]


def test_shared_prefix_is_not_a_public_dataset_setting(tmp_path: Path) -> None:
    source = tmp_path / "sharegpt.jsonl"
    source.touch()
    with pytest.raises(ValueError, match="shared_prefix"):
        DatasetConfig(
            path=source,
            profile="sharegpt-multi",
            shared_prefix=True,
            work_dir=tmp_path / "work",
        )
