"""openai-messages Dataset Plugin owns Normalizer (TDD seam)."""

from __future__ import annotations

import inspect

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileBatchContext,
    ProfileBatchLimits,
    ProfileInputBatch,
    canonical_records,
    normalize_profile_batch,
    source_record_batch,
)
from perf_benchmark.datasets.preparation.profiles import built_in_profile_definitions
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog


def test_openai_messages_normalizer_lives_in_dataset_plugin_package() -> None:
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "openai-messages"
    )
    module = inspect.getmodule(definition.factory)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.dataset.openai_messages"
    )


def test_openai_messages_plugin_normalizes_exact_schema() -> None:
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "openai-messages"
    )
    row = {
        "id": "request-1",
        "messages": [
            {"role": "user", "content": "inspect"},
            {"role": "assistant", "content": "result"},
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 4},
        "token_name": "user-7",
        "created": "2026-08-07T10:30:00+00:00",
        "response_body_content": "historical answer",
    }
    batch = ProfileInputBatch(
        source_record_batch([row]),
        ProfileBatchContext(
            ("rows.jsonl:1",),
            (3,),
            1,
            ProfileBatchLimits(8, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )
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
    assert record.input_kind == CanonicalInputKind.CHAT
    assert isinstance(record.model_input, ChatInput)
    assert record.user_key == "user-7"
    assert record.historical_response == "historical answer"


def test_openai_messages_dataset_catalog_source_is_plugin_package() -> None:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    source = next(
        item["source"]
        for item in catalog.installed()
        if item["plugin"] == "openai-messages-dataset"
    )
    assert source.startswith("perf_benchmark.plugins.dataset.openai_messages")
