"""field-map Dataset Plugin owns its normalizer."""

from __future__ import annotations

from support import dataset_plugin

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.corpus import InputKind
from perf_benchmark.corpus.normalization import (
    BatchContext,
    BatchLimits,
    InputBatch,
    canonical_records,
    normalize_batch,
    source_record_batch,
)
def test_field_map_plugin_maps_configured_fields_to_chat_canonical() -> None:
    instance = dataset_plugin(
        "field-map-dataset",
        path="rows.jsonl",
        settings={"prompt": "question", "answer": "gold", "id": "qid"},
    )
    provider = instance.provider
    batch = InputBatch(
        source_record_batch([{"qid": "q-7", "question": "What is 2+2?", "gold": "4"}]),
        BatchContext(
            ("rows.jsonl:1",),
            (2,),
            1,
            BatchLimits(8, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )
    normalized = normalize_batch(
        provider.create_normalizer(),
        batch,
        f"{instance.plugin}@{instance.version}",
        capabilities=provider.capabilities,
        unit_kind="independent",
    )
    records = tuple(record for output in normalized.batches for record in canonical_records(output))
    assert len(records) == 1
    record = records[0]
    assert record.source_request_id == "q-7"
    assert record.source_order == 2
    assert record.input_kind == InputKind.CHAT
    assert record.model_input == ChatInput((Message("user", "What is 2+2?"),))
    assert record.historical_response == "4"
    assert record.metadata == {
        "dataset_plugin": "field-map-dataset",
        "prompt_field": "question",
    }
