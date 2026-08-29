"""field-map Dataset Plugin owns Profile Normalizer (TDD seam)."""

from __future__ import annotations

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import InputKind
from perf_benchmark.corpus.normalization import (
    BatchContext,
    BatchLimits,
    InputBatch,
    canonical_records,
    normalize_batch,
    source_record_batch,
)
from perf_benchmark.datasets.preparation.profiles import built_in_profile_definitions


def test_field_map_plugin_maps_configured_fields_to_chat_canonical() -> None:
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "field-map"
    )
    batch = InputBatch(
        source_record_batch(
            [{"qid": "q-7", "question": "What is 2+2?", "gold": "4"}]
        ),
        BatchContext(
            ("rows.jsonl:1",),
            (2,),
            1,
            BatchLimits(8, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )
    normalized = normalize_batch(
        definition.create({"prompt": "question", "answer": "gold", "id": "qid"}),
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
    assert record.source_request_id == "q-7"
    assert record.source_order == 2
    assert record.input_kind == InputKind.CHAT
    assert record.model_input == ChatInput((Message("user", "What is 2+2?"),))
    assert record.historical_response == "4"
    assert record.metadata == {"profile": "field-map", "prompt_field": "question"}
