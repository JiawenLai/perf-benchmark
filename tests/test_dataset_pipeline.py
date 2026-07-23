from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from perf_benchmark.datasets.pipeline.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import (
    DatasetPipeline,
    DatasetPrepareConfig,
    dataset_manifest_dict,
)
from perf_benchmark.datasets.io.readers import JsonlReader


def _prepare(path: Path, work_dir: Path, builder):
    return DatasetPipeline(
        reader=JsonlReader(),
        normalizer=OpenAIMessagesNormalizer(),
        builder=builder,
    ).prepare(
        path,
        DatasetPrepareConfig(
            work_dir=work_dir,
            ingest_batch_rows=2,
            ingest_batch_bytes=1024,
            cache_policy="reuse",
        ),
    )


def test_independent_pipeline_writes_disk_backed_units(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    source = write_jsonl("requests.jsonl", openai_rows)

    prepared = _prepare(source, tmp_path / "work", IndependentRequestBuilder())

    assert prepared.manifest.raw_count == 3
    assert prepared.manifest.normalized_count == 3
    assert prepared.manifest.unit_count == 3
    assert Path(prepared.store_uri).exists()
    with sqlite3.connect(prepared.store_uri) as connection:
        rows = connection.execute(
            "SELECT unit_id, kind, input_tokens, output_tokens FROM workload_units ORDER BY unit_id"
        ).fetchall()
    assert rows == [
        ("req-1", "request", 4, 2),
        ("req-2", "request", 5, 3),
        ("req-3", "request", 6, 4),
    ]


def test_openai_messages_pipeline_preserves_tool_message_fields(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "tool-messages.jsonl",
        [
            {
                "id": "tool-request",
                "messages": [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"id": "call-1", "type": "function"}],
                    },
                    {"role": "tool", "content": "done", "tool_call_id": "call-1"},
                ],
                "tools": [{"type": "function", "function": {"name": "lookup"}}],
            }
        ],
    )

    prepared = _prepare(source, tmp_path / "work", IndependentRequestBuilder())

    with sqlite3.connect(prepared.store_uri) as connection:
        request = json.loads(
            connection.execute("SELECT request_json FROM workload_units").fetchone()[0]
        )
    assert request["input"]["messages"][0]["extra"]["tool_calls"][0]["id"] == "call-1"
    assert request["input"]["messages"][1]["extra"]["tool_call_id"] == "call-1"


def test_independent_builder_accepts_row_and_byte_batch_limits() -> None:
    builder = IndependentRequestBuilder(batch_rows=7, batch_bytes=1234)

    assert builder.fingerprint() == {"batch_rows": 7, "batch_bytes": 1234}


def test_pipeline_reuses_content_addressed_prepared_cache(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    source = write_jsonl("requests.jsonl", openai_rows)
    work_dir = tmp_path / "work"

    first = _prepare(source, work_dir, IndependentRequestBuilder())
    second = _prepare(source, work_dir, IndependentRequestBuilder())

    assert first.snapshot_id == second.snapshot_id
    assert first.store_uri == second.store_uri
    assert Path(first.store_uri).stat().st_mtime_ns == Path(second.store_uri).stat().st_mtime_ns


def test_pipeline_manifest_records_transform_name_and_version(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    class MarkerTransform:
        name = "marker"
        version = "2"

        def apply(self, value):
            return value

    source = write_jsonl("requests.jsonl", openai_rows)
    prepared = DatasetPipeline(
        JsonlReader(),
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
        transforms=(MarkerTransform(),),
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work"))

    assert prepared.manifest.plugin_versions["marker"] == "2"
    assert dataset_manifest_dict(prepared.manifest)["plugin_versions"]["marker"] == "2"


def test_conversation_builder_groups_sorts_and_splits_idle_gaps(
    tmp_path: Path, write_jsonl
) -> None:
    rows = [
        {
            "id": "a-2",
            "token_name": "a",
            "created": 12,
            "messages": [{"role": "user", "content": "2"}],
        },
        {
            "id": "b-1",
            "token_name": "b",
            "created": 11,
            "messages": [{"role": "user", "content": "b"}],
        },
        {
            "id": "a-1",
            "token_name": "a",
            "created": 10,
            "messages": [{"role": "user", "content": "1"}],
        },
        {
            "id": "a-3",
            "token_name": "a",
            "created": 1000,
            "messages": [{"role": "user", "content": "3"}],
        },
    ]
    source = write_jsonl("sessions.jsonl", rows)

    prepared = _prepare(
        source,
        tmp_path / "work",
        ConversationTraceBuilder(
            allow_user_key_fallback=True,
            idle_gap_seconds=100,
        ),
    )

    with sqlite3.connect(prepared.store_uri) as connection:
        units = connection.execute(
            "SELECT unit_id, group_key, turn_count FROM workload_units "
            "ORDER BY historical_start_ns, unit_id"
        ).fetchall()
        a_first_turns = connection.execute(
            "SELECT source_request_id FROM workload_turns WHERE unit_id = ? ORDER BY ordinal",
            (units[0][0],),
        ).fetchall()
    assert [(row[1], row[2]) for row in units] == [("a", 2), ("b", 1), ("a", 1)]
    assert a_first_turns == [("a-1",), ("a-2",)]


def test_conversation_builder_prefers_explicit_conversation_id(tmp_path: Path, write_jsonl) -> None:
    rows = [
        {
            "id": "1",
            "token_name": "same-user",
            "conversation_id": "c1",
            "created": 1,
            "messages": [{"role": "user", "content": "1"}],
        },
        {
            "id": "2",
            "token_name": "same-user",
            "conversation_id": "c2",
            "created": 2,
            "messages": [{"role": "user", "content": "2"}],
        },
    ]
    source = write_jsonl("sessions.jsonl", rows)

    prepared = _prepare(
        source,
        tmp_path / "work",
        ConversationTraceBuilder(allow_user_key_fallback=True, idle_gap_seconds=100),
    )

    with sqlite3.connect(prepared.store_uri) as connection:
        groups = connection.execute(
            "SELECT group_key FROM workload_units ORDER BY group_key"
        ).fetchall()
    assert groups == [("c1",), ("c2",)]


def test_user_fallback_without_idle_gap_keeps_one_legacy_user_session(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "legacy-user-replay.jsonl",
        [
            {
                "id": "later",
                "token_name": "same-user",
                "created": 1_000_000,
                "messages": [{"role": "user", "content": "later"}],
            },
            {
                "id": "earlier",
                "token_name": "same-user",
                "created": 1,
                "messages": [{"role": "user", "content": "earlier"}],
            },
        ],
    )

    prepared = _prepare(
        source,
        tmp_path / "work",
        ConversationTraceBuilder(allow_user_key_fallback=True),
    )

    with sqlite3.connect(prepared.store_uri) as connection:
        sessions = connection.execute(
            "SELECT group_key, turn_count FROM workload_units"
        ).fetchall()
        turns = connection.execute(
            "SELECT source_request_id FROM workload_turns ORDER BY ordinal"
        ).fetchall()
    assert sessions == [("same-user", 2)]
    assert turns == [("earlier",), ("later",)]


def test_user_fallback_splits_when_idle_gap_equals_threshold(tmp_path: Path, write_jsonl) -> None:
    source = write_jsonl(
        "exact-idle-gap.jsonl",
        [
            {
                "id": "first",
                "token_name": "same-user",
                "created": 10,
                "messages": [{"role": "user", "content": "first"}],
            },
            {
                "id": "second",
                "token_name": "same-user",
                "created": 110,
                "messages": [{"role": "user", "content": "second"}],
            },
        ],
    )

    prepared = _prepare(
        source,
        tmp_path / "work",
        ConversationTraceBuilder(allow_user_key_fallback=True, idle_gap_seconds=100),
    )

    with sqlite3.connect(prepared.store_uri) as connection:
        sessions = connection.execute(
            "SELECT group_key, turn_count FROM workload_units ORDER BY historical_start_ns"
        ).fetchall()
    assert sessions == [("same-user", 1), ("same-user", 1)]
