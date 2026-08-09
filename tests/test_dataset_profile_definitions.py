from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.preparation import MediaLocator
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileBatchContext,
    ProfileBatchLimits,
    ProfileInputBatch,
    canonical_records,
    normalize_profile_batch,
    source_record_batch,
)
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCatalog,
    built_in_profile_definitions,
)

def _batch(row, *, source_order=0) -> ProfileInputBatch:
    return ProfileInputBatch(
        source_record_batch([row]),
        ProfileBatchContext(
            ("rows.jsonl:1",),
            (source_order,),
            1,
            ProfileBatchLimits(8, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )


def _row(**overrides):
    value = {
        "id": "request-1",
        "messages": [
            {"role": "user", "content": "inspect"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "result"},
                    {"type": "image_url", "image_url": {"url": "source://image/1"}},
                ],
            },
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 4},
        "token_name": "user-7",
        "created": "2026-08-07T10:30:00+00:00",
        "tools": [{"type": "function", "function": {"name": "lookup"}}],
        "response_body_content": "historical answer",
    }
    value.update(overrides)
    return value


def test_openai_messages_profile_normalizes_only_its_exact_source_schema():
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "openai-messages"
    )
    assert definition.version == "2"
    batch = _batch(_row(), source_order=3)

    normalized = normalize_profile_batch(
        definition.create({}),
        batch,
        f"{definition.name}@{definition.version}",
        capabilities=definition.capabilities,
        unit_kind="independent",
    )

    records = tuple(
        record for output in normalized.batches for record in canonical_records(output)
    )
    assert len(records) == 1
    record = records[0]
    assert record.source_request_id == "request-1"
    assert record.source_order == 3
    assert record.user_key == "user-7"
    assert record.source_created_at == datetime(2026, 8, 7, 10, 30, tzinfo=timezone.utc)
    assert record.historical_usage.prompt_tokens == 11
    assert record.historical_usage.completion_tokens == 4
    assert record.historical_response == "historical answer"
    assert "source_ref" not in record.metadata
    assert isinstance(record.model_input, ChatInput)
    assert record.model_input.tools == (
        {"type": "function", "function": {"name": "lookup"}},
    )
    assert isinstance(record.model_input.messages[1].content[1], MediaLocator)


@pytest.mark.parametrize(
    "invalid",
    [
        {"id": None},
        {"messages": None},
        {"usage": {"prompt_tokens": 1}},
        {"usage": {"prompt_tokens": 1, "completion_tokens": "4"}},
        {"token_name": None},
        {"created": None},
    ],
)
def test_openai_messages_profile_rejects_missing_or_invalid_required_values(invalid):
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "openai-messages"
    )

    with pytest.raises(ValueError):
        result = normalize_profile_batch(
            definition.create({}),
            _batch(_row(**invalid)),
            f"{definition.name}@{definition.version}",
            capabilities=definition.capabilities,
            unit_kind="independent",
        )
        tuple(result.batches)


def test_openai_messages_profile_does_not_accept_legacy_fallback_aliases():
    row = _row()
    row.pop("id")
    row.pop("messages")
    row.pop("usage")
    row.pop("token_name")
    row.pop("created")
    row.update(
        {
            "source_ref": "fallback-id",
            "request_body": {"messages": [{"role": "user", "content": "ignored"}]},
            "response_body": {"usage": {"prompt_tokens": 1, "completion_tokens": 1}},
            "user_id": "fallback-user",
            "created_at": "2026-08-07T10:30:00Z",
        }
    )
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "openai-messages"
    )

    with pytest.raises(ValueError):
        result = normalize_profile_batch(
            definition.create({}),
            _batch(row),
            f"{definition.name}@{definition.version}",
            capabilities=definition.capabilities,
            unit_kind="independent",
        )
        tuple(result.batches)


def test_external_profile_discovery_is_definition_owned(monkeypatch):
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "openai-messages"
    )
    external = SimpleNamespace(
        name="external-profile", load=lambda: replace(definition, name="external-profile")
    )
    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.profiles.entry_points",
        lambda: {"perf_benchmark.dataset_profiles": (external,)},
    )

    assert ProfileCatalog.discover().resolve("external-profile").version == definition.version
