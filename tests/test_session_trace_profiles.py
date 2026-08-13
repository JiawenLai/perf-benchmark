from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from perf_benchmark.core.models import ChatInput, WorkloadView
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.preparer import DatasetPreparer
from perf_benchmark.datasets.preparation.routes import resolve_source_route
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileBatchContext,
    ProfileBatchLimits,
    ProfileInputBatch,
    canonical_records,
    normalize_profile_batch,
    source_record_batch,
)
from perf_benchmark.datasets.preparation.profiles import built_in_profile_definitions


def _batch(row: dict[str, object], source_order: int = 3) -> ProfileInputBatch:
    return ProfileInputBatch(
        source_record_batch([row]),
        ProfileBatchContext(
            ("conversation.jsonl:1",),
            (source_order,),
            1,
            ProfileBatchLimits(16, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )


def _records(profile: str, row: dict[str, object]):
    definition = next(item for item in built_in_profile_definitions() if item.name == profile)
    normalized = normalize_profile_batch(
        definition.create({}),
        _batch(row),
        f"{definition.name}@{definition.version}",
        capabilities=definition.capabilities,
        unit_kind="session" if "session" in definition.capabilities.unit_kinds else "independent",
    )
    return tuple(record for batch in normalized.batches for record in canonical_records(batch))


def _records_batch(profile: str, rows: list[dict[str, object]], unit_kind: str):
    definition = next(item for item in built_in_profile_definitions() if item.name == profile)
    batch = ProfileInputBatch(
        source_record_batch(rows),
        ProfileBatchContext(
            tuple(f"fixture:{index}" for index in range(len(rows))),
            tuple(range(len(rows))),
            1,
            ProfileBatchLimits(16, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )
    normalized = normalize_profile_batch(
        definition.create({}),
        batch,
        f"{definition.name}@{definition.version}",
        capabilities=definition.capabilities,
        unit_kind=unit_kind,
    )
    return tuple(record for output in normalized.batches for record in canonical_records(output))


def test_conversation_profile_requires_explicit_identity_and_preserves_session_facts():
    records = _records(
        "sharegpt-multi",
        {
            "id": "conversation-1",
            "user_key": "user-1",
            "created": "2026-08-07T10:00:00+00:00",
            "conversations": [
                {"from": "human", "value": "first"},
                {"from": "gpt", "value": "answer"},
                {"from": "human", "value": "second"},
                {"from": "gpt", "value": "answer 2"},
            ],
        },
    )

    assert [record.source_request_id for record in records] == [
        "conversation-1:0",
        "conversation-1:1",
    ]
    assert [record.conversation_key for record in records] == ["conversation-1"] * 2
    assert [record.turn_ordinal for record in records] == [0, 1]
    assert [record.user_key for record in records] == ["user-1"] * 2
    assert [record.source_created_at for record in records] == [
        datetime(2026, 8, 7, 10, tzinfo=timezone.utc)
    ] * 2
    assert all(isinstance(record.model_input, ChatInput) for record in records)

    request_candidate = tuple(
        WorkloadConstruction(WorkloadView.REQUEST).iter_construct(records)
    )
    session_candidate = tuple(
        WorkloadConstruction(WorkloadView.SESSION).iter_construct(records)
    )
    assert len(request_candidate) == 1
    assert request_candidate[0].candidate_id == "conversation-1"
    assert request_candidate[0].record_ids == ("conversation-1:1",)
    assert len(session_candidate) == 1
    assert session_candidate[0].record_ids == (
        "conversation-1:0",
        "conversation-1:1",
    )


@pytest.mark.parametrize("identity", ["title", "conversation_id"])
def test_conversation_profile_does_not_fallback_to_identity_aliases(identity):
    row = {
        identity: "conversation-1",
        "conversations": [
            {"from": "human", "value": "first"},
            {"from": "gpt", "value": "answer"},
        ],
    }
    with pytest.raises(ValueError, match="conversation identity is required"):
        _records("sharegpt-multi", row)


def test_conversation_profile_rejects_mixed_user_keys():
    row = {
        "id": "conversation-1",
        "user_key": ["user-1", "user-2"],
        "conversations": [
            {"from": "human", "value": "first"},
            {"from": "gpt", "value": "answer"},
        ],
    }
    with pytest.raises(ValueError, match="user_key"):
        _records("sharegpt-multi", row)


def test_session_preparation_reopens_complete_candidates_without_source_schema(tmp_path):
    source = tmp_path / "conversation.jsonl"
    source.write_text(
        json.dumps(
            {
                "id": "conversation-1",
                "user_key": "user-1",
                "created": "2026-08-07T10:00:00Z",
                "conversations": [
                    {"from": "human", "value": "first"},
                    {"from": "gpt", "value": "answer"},
                    {"from": "human", "value": "second"},
                    {"from": "gpt", "value": "answer 2"},
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    route = replace(
        resolve_source_route(profile="sharegpt-multi"),
        unit_kind="session",
    )
    prepared = DatasetPreparer(tmp_path / "work").prepare_source(source, route)
    from perf_benchmark.datasets.preparation import PreparedDatasetStore

    construction = WorkloadConstruction(WorkloadView.SESSION)
    candidate = next(PreparedDatasetStore.open_candidates(prepared, construction))
    records = tuple(
        PreparedDatasetStore.open_candidate_records(
            prepared, construction, candidate.candidate_id
        )
    )
    assert candidate.record_ids == ("conversation-1:0", "conversation-1:1")
    assert [record.user_key for record in records] == ["user-1", "user-1"]
    assert [record.turn_ordinal for record in records] == [0, 1]
    assert all(not hasattr(record, "conversations") for record in records)


def _trace_records(row: dict[str, object]):
    definition = next(item for item in built_in_profile_definitions() if item.name == "production-trace")
    normalizer = definition.create(
        {
            "body_allowlist": ("temperature",),
            "header_allowlist": ("x-tenant",),
            "hmac_key": "secret",
        }
    )
    normalized = normalize_profile_batch(
        normalizer,
        _batch(row),
        "production-trace@2",
        capabilities=definition.capabilities,
        unit_kind="independent",
    )
    return tuple(record for batch in normalized.batches for record in canonical_records(batch))


def test_production_trace_uses_one_explicit_envelope_without_alias_fallbacks():
    records = _trace_records(
        {
            "request_id": "trace-1",
            "timestamp": "2026-08-07T10:00:00Z",
            "headers": {"X-Tenant": "tenant-secret"},
            "request_body": {
                "model": "trace-model",
                "messages": [{"role": "user", "content": "private prompt"}],
                "max_tokens": 7,
                "temperature": 0.2,
            },
        }
    )
    assert records[0].source_request_id == "trace-1"
    assert records[0].source_created_at == datetime(2026, 8, 7, 10, tzinfo=timezone.utc)
    assert records[0].metadata["trace_body_overrides"] == {"temperature": 0.2}
    assert "tenant-secret" not in json.dumps(dict(records[0].metadata))
    assert "private prompt" not in json.dumps(dict(records[0].metadata))


@pytest.mark.parametrize(
    "row",
    [
        {"id": "fallback", "messages": [{"role": "user", "content": "wrong"}]},
        {
            "request_id": "trace-1",
            "created_at": "2026-08-07T10:00:00Z",
            "request_body": {"messages": [{"role": "user", "content": "wrong"}]},
        },
    ],
)
def test_production_trace_rejects_missing_canonical_envelope_fields(row):
    with pytest.raises(ValueError):
        _trace_records(row)


def test_production_trace_rejects_string_request_body_without_source_fallback():
    with pytest.raises(ValueError, match="request_body must be an object"):
        _trace_records(
            {
                "request_id": "trace-1",
                "timestamp": "2026-08-07T10:00:00Z",
                "request_body": json.dumps(
                    {"messages": [{"role": "user", "content": "wrong"}]}
                ),
            }
        )


def test_production_trace_body_allowlist_uses_exact_json_field_names():
    row = {
        "request_id": "trace-1",
        "timestamp": "2026-08-07T10:00:00Z",
        "request_body": {
            "messages": [{"role": "user", "content": "private prompt"}],
            "Temperature": 0.2,
        },
    }
    with pytest.raises(ValueError, match="Temperature"):
        _trace_records(row)


def test_production_trace_rejects_credential_message_extras():
    with pytest.raises(ValueError, match="forbidden field"):
        _trace_records(
            {
                "request_id": "trace-1",
                "timestamp": "2026-08-07T10:00:00Z",
                "request_body": {
                    "messages": [
                        {
                            "role": "user",
                            "content": "private prompt",
                            "authorization": "secret",
                        }
                    ]
                },
            }
        )


def test_production_trace_preserves_canonical_content_and_tool_structure():
    records = _trace_records(
        {
            "request_id": "trace-1",
            "timestamp": "2026-08-07T10:00:00Z",
            "request_body": {
                "messages": [
                    {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "answer"}],
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "function": {"name": "lookup", "arguments": "{}"},
                            }
                        ],
                    }
                ],
                "tools": [{"type": "function", "function": {"name": "lookup"}}],
                "tool_choice": {"type": "function", "function": {"name": "lookup"}},
            },
        }
    )
    message = records[0].model_input.messages[0]
    assert message.extra["tool_calls"][0]["id"] == "call-1"
    assert records[0].model_input.tools[0]["function"]["name"] == "lookup"
    assert records[0].model_input.tool_choice["type"] == "function"


def test_production_trace_rejects_nested_credential_controls():
    with pytest.raises(ValueError):
        _trace_records(
            {
                "request_id": "trace-1",
                "timestamp": "2026-08-07T10:00:00Z",
                "request_body": {
                    "messages": [{"role": "user", "content": "private prompt"}],
                    "temperature": {"credential": "secret"},
                },
            }
        )


@pytest.mark.parametrize(
    "control",
    [
        "API_KEY",
        "client-secret",
        "x-api-key",
        "access_token",
        "tenant_secret",
        "hmac_key",
        "client_key",
        "signing_key",
    ],
)
def test_production_trace_rejects_credential_like_allowlisted_controls(control):
    with pytest.raises(ValueError, match="reserved fields"):
        definition = next(item for item in built_in_profile_definitions() if item.name == "production-trace")
        definition.create(
            {
                "body_allowlist": (control,),
                "header_allowlist": (),
                "hmac_key": "secret",
            }
        )


def test_conversation_profile_rejects_malformed_loogle_pairs():
    with pytest.raises(ValueError, match="loogle QA pair must be an object"):
        _records(
            "loogle",
            {"id": "doc-1", "input": "document", "qa_pairs": [{"Q": "ok", "A": "yes"}, "bad"]},
        )


@pytest.mark.parametrize("profile", ["sharegpt-multi", "loogle"])
def test_conversation_profiles_publish_both_explicit_workload_views(profile):
    definition = next(item for item in built_in_profile_definitions() if item.name == profile)
    assert definition.capabilities.unit_kinds == ("independent", "session")


def test_swe_profile_preserves_per_turn_snapshots_and_created_order():
    rows = [
        {
            "id": "turn-1",
            "token_name": "swe-task",
            "created": 100,
            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
            "messages": [{"role": "user", "content": "first"}],
            "tools": [{"type": "function", "function": {"name": "read"}}],
            "tool_choice": {"type": "function", "function": {"name": "read"}},
            "max_tokens": 7,
            "temperature": 0.1,
        },
        {
            "id": "turn-2",
            "token_name": "swe-task",
            "created": 101,
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            "messages": [
                {"role": "assistant", "content": "history", "tool_calls": [{"id": "c1"}]},
                {"role": "tool", "content": "result", "tool_call_id": "c1"},
                {"role": "user", "content": "second"},
            ],
            "tools": [{"type": "function", "function": {"name": "write"}}],
            "tool_choice": "auto",
            "max_tokens": 11,
            "temperature": 0.7,
        },
    ]
    records = _records_batch("swe", rows, "session")

    assert [record.session_key for record in records] == ["swe-task", "swe-task"]
    assert [record.turn_ordinal for record in records] == [0, 1]
    assert [record.request_projection_id for record in records] == ["turn-1", "turn-2"]
    assert [record.requested_output_limit for record in records] == [7, 11]
    assert [record.model_input.tools[0]["function"]["name"] for record in records] == [
        "read",
        "write",
    ]
    assert records[1].model_input.messages[0].extra["tool_calls"][0]["id"] == "c1"
    assert records[1].model_input.messages[1].extra["tool_call_id"] == "c1"
    assert records[0].metadata["request_controls"]["temperature"] == 0.1
    assert records[1].metadata["request_controls"]["temperature"] == 0.7

    request_candidates = tuple(
        WorkloadConstruction(WorkloadView.REQUEST).iter_construct(records)
    )
    session_candidates = tuple(
        WorkloadConstruction(WorkloadView.SESSION).iter_construct(records)
    )
    assert [candidate.candidate_id for candidate in request_candidates] == [
        "turn-1",
        "turn-2",
    ]
    assert len(session_candidates) == 1
    assert session_candidates[0].candidate_id == "swe-task"
    assert session_candidates[0].record_ids == ("turn-1", "turn-2")


def test_swe_profile_rejects_ambiguous_or_non_increasing_created_order():
    row = {
        "token_name": "swe-task",
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        "messages": [{"role": "user", "content": "prompt"}],
    }
    with pytest.raises(ValueError, match="ambiguous created Turn order"):
        _records_batch(
            "swe",
            [
                {**row, "id": "turn-1", "created": 100},
                {**row, "id": "turn-2", "created": 100},
            ],
            "session",
        )
