from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.preparation import MediaLocator
from perf_benchmark.datasets.preparation.loaders import (
    DatasetProvenance,
    PhysicalBatch,
    PhysicalRecord,
)
from perf_benchmark.datasets.preparation.profiles import (
    DatasetProbe,
    ProfileCatalog,
    ProfileProbeConclusion,
    built_in_profile_definitions,
)

_PROVENANCE = DatasetProvenance("local", "rows.jsonl")


def _batch(record: PhysicalRecord) -> PhysicalBatch:
    return PhysicalBatch((record,), _PROVENANCE)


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
        "response_body_content": {"finish_reason": "tool_calls"},
    }
    value.update(overrides)
    return value


def test_openai_messages_profile_normalizes_only_its_exact_source_schema():
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "openai-messages"
    )
    batch = _batch(PhysicalRecord("rows.jsonl:1", 3, _row()))

    normalized = definition.create({}).normalize(batch)

    assert len(normalized.records) == 1
    record = normalized.records[0]
    assert record.source_request_id == "request-1"
    assert record.source_order == 3
    assert record.user_key == "user-7"
    assert record.source_created_at == datetime(2026, 8, 7, 10, 30, tzinfo=timezone.utc)
    assert record.historical_usage.prompt_tokens == 11
    assert record.historical_usage.completion_tokens == 4
    assert record.historical_response == {"finish_reason": "tool_calls"}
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
        definition.create({}).normalize(
            _batch(PhysicalRecord("rows.jsonl:1", 0, _row(**invalid)))
        )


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
        definition.create({}).normalize(
            _batch(PhysicalRecord("rows.jsonl:1", 0, row))
        )


def test_profile_probe_and_external_discovery_are_definition_owned(monkeypatch):
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "openai-messages"
    )
    result = definition.probe(DatasetProbe((PhysicalRecord("probe:1", 0, _row()),)))
    external = SimpleNamespace(
        name="external-profile", load=lambda: replace(definition, name="external-profile")
    )
    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.profiles.entry_points",
        lambda: {"perf_benchmark.dataset_profiles": (external,)},
    )

    assert result.conclusion is ProfileProbeConclusion.MATCH
    assert ProfileCatalog.discover().resolve("external-profile").version == definition.version
