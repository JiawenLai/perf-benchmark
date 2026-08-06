from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from perf_benchmark.application.dataset_assembly import resolve_dataset_assembly_plan
from perf_benchmark.datasets.pipeline.composition import build_dataset_components
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    ResultsConfig,
    RecordedContextConfig,
    TargetConfig,
    ZeroThinkTimeConfig,
)
from perf_benchmark.datasets.recipes.conversation import (
    ConversationTurnNormalizer,
    ConversationTurnReader,
)
from perf_benchmark.datasets.pipeline.builders import ConversationTraceBuilder
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import JsonArrayReader


def _source(tmp_path: Path) -> Path:
    source = tmp_path / "sharegpt.json"
    source.write_text(
        json.dumps(
            [
                {
                    "id": "conversation-1",
                    "conversations": [
                        {"from": "human", "value": "first question"},
                        {"from": "gpt", "value": "first answer"},
                        {"from": "human", "value": "second question"},
                        {"from": "gpt", "value": "second answer"},
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )
    return source


def test_recorded_sharegpt_turns_contain_full_historical_snapshots(
    tmp_path: Path,
) -> None:
    records = list(
        ConversationTurnReader(
            JsonArrayReader(), recipe="sharegpt-multi", context_mode="recorded"
        ).read(_source(tmp_path))
    )

    assert len(records) == 2
    assert records[0].value["messages"] == [{"role": "user", "content": "first question"}]
    assert records[1].value["messages"] == [
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second question"},
    ]
    assert [record.value["answer"] for record in records] == [
        "first answer",
        "second answer",
    ]


def test_sharegpt_swift_conversation_schema_is_normalized(tmp_path: Path) -> None:
    source = tmp_path / "sharegpt-swift.json"
    source.write_text(
        json.dumps([{"id": "swift", "conversation": [
            {"human": "first question", "assistant": "first answer"},
            {"human": "second question", "assistant": "second answer"},
        ]}]),
        encoding="utf-8",
    )
    records = list(
        ConversationTurnReader(
            JsonArrayReader(), recipe="sharegpt-multi", context_mode="recorded"
        ).read(source)
    )
    assert [record.value["answer"] for record in records] == ["first answer", "second answer"]
    assert records[1].value["messages"][-1] == {
        "role": "user", "content": "second question"
    }


def test_append_actual_sharegpt_turns_only_contain_incremental_input(
    tmp_path: Path,
) -> None:
    records = list(
        ConversationTurnReader(
            JsonArrayReader(),
            recipe="sharegpt-multi",
            context_mode="append-actual",
        ).read(_source(tmp_path))
    )

    assert [record.value["messages"] for record in records] == [
        [{"role": "user", "content": "first question"}],
        [{"role": "user", "content": "second question"}],
    ]
    assert [record.value["sequence"] for record in records] == [0, 1]
    assert all(record.value["conversation_id"] == "conversation-1" for record in records)


def test_conversation_turn_normalizer_preserves_group_and_turn_order(
    tmp_path: Path,
) -> None:
    raw = list(
        ConversationTurnReader(
            JsonArrayReader(), recipe="sharegpt-multi", context_mode="recorded"
        ).read(_source(tmp_path))
    )[1]

    normalized = ConversationTurnNormalizer("sharegpt-multi").normalize(raw)

    assert normalized.source_request_id == "conversation-1:1"
    assert normalized.conversation_key == "conversation-1"
    assert normalized.stable_sequence == 1
    assert [message.content for message in normalized.input.messages] == [
        "first question",
        "first answer",
        "second question",
    ]


def test_sharegpt_recipe_builds_one_disk_backed_conversation(tmp_path: Path) -> None:
    prepared = DatasetPipeline(
        ConversationTurnReader(JsonArrayReader(), recipe="sharegpt-multi", context_mode="recorded"),
        ConversationTurnNormalizer("sharegpt-multi"),
        ConversationTraceBuilder(),
    ).prepare(
        _source(tmp_path),
        DatasetPrepareConfig(work_dir=tmp_path / "prepared"),
    )

    with sqlite3.connect(prepared.store_uri) as connection:
        unit = connection.execute("SELECT group_key, turn_count FROM workload_units").fetchone()
        turns = connection.execute(
            "SELECT ordinal, source_request_id FROM workload_turns ORDER BY ordinal"
        ).fetchall()

    assert prepared.manifest.normalized_count == 2
    assert prepared.manifest.unit_count == 1
    assert prepared.manifest.diagnostics.data_plane == "arrow-record-batch"
    assert unit == ("conversation-1", 2)
    assert turns == [(0, "conversation-1:0"), (1, "conversation-1:1")]


def _effective_config(
    tmp_path: Path, context: RecordedContextConfig | AppendActualOutputContextConfig
) -> EffectiveConfig:
    return EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=tmp_path / "sharegpt.json",
            normalizer={"kind": "sharegpt-multi"},
            work_dir=tmp_path / "work",
        ),
        workload=FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time=ZeroThinkTimeConfig(),
            context=context,
        ),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )


def test_application_derives_conversation_reader_context_mode(tmp_path: Path) -> None:
    recorded = _effective_config(tmp_path, RecordedContextConfig())
    append_actual = _effective_config(tmp_path, AppendActualOutputContextConfig())

    recorded_components = build_dataset_components(
        resolve_dataset_assembly_plan(recorded.dataset, recorded.workload)
    )
    append_components = build_dataset_components(
        resolve_dataset_assembly_plan(append_actual.dataset, append_actual.workload)
    )
    recorded_reader = recorded_components.reader
    append_reader = append_components.reader

    assert isinstance(recorded_reader, ConversationTurnReader)
    assert recorded_reader.context_mode == "recorded"
    assert append_reader.context_mode == "append-actual"
    assert isinstance(recorded_components.normalizer, ConversationTurnNormalizer)
