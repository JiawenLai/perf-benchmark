from __future__ import annotations

from pathlib import Path

from perf_benchmark.datasets.preparation import (
    CanonicalRecordStore,
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    CompletionInput,
    PreparationJournal,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.cache import PreparedDatasetCache


def _publish(path: Path):
    return PreparedDatasetStore.publish(
        path,
        records=(
            CanonicalWorkloadRecord(
                source_request_id="one",
                model_input=CompletionInput("hello"),
                input_kind=CanonicalInputKind.COMPLETION,
                source_order=0,
            ),
        ),
        journal=PreparationJournal(counts={"canonical": 1}),
    )


def test_best_effort_cache_key_uses_only_configuration_locator_and_seed(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    prepared = _publish(tmp_path / "prepared")

    first = cache.lookup({"input_kind": "chat"}, "owner/name", 7)
    assert first.status == "miss"
    cache.store({"input_kind": "chat"}, "owner/name", 7, prepared)
    hit = cache.lookup({"input_kind": "chat"}, "owner/name", 7)
    assert hit.status == "hit"
    assert hit.reference is not None
    assert tuple(PreparedDatasetStore.open_records(hit.reference))[0].source_request_id == "one"

    assert cache.lookup({"input_kind": "completion"}, "owner/name", 7).status == "miss"
    assert cache.lookup({"input_kind": "chat"}, "other/name", 7).status == "miss"
    assert cache.lookup({"input_kind": "chat"}, "owner/name", 8).status == "miss"


def test_cache_bypass_and_cleanup_are_observable(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    prepared = _publish(tmp_path / "prepared")
    cache.store({}, "local.jsonl", 1, prepared)

    assert cache.lookup({}, "local.jsonl", 1, bypass=True).status == "bypass"
    assert cache.cleanup() == 1
    assert cache.lookup({}, "local.jsonl", 1).status == "miss"


def test_cache_recognizes_legacy_and_candidate_prepared_dataset_formats(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    prepared = _publish(tmp_path / "prepared")
    cache.store({}, "candidate", 1, prepared)

    candidate_hit = cache.lookup({}, "candidate", 1)
    assert candidate_hit.status == "hit"
    assert candidate_hit.reference.schema_version == "canonical-workload-v2"
    assert candidate_hit.reference.record_format == "sqlite"

    legacy_prepared = CanonicalRecordStore.publish(
        tmp_path / "legacy-prepared",
        records=(
            CanonicalWorkloadRecord(
                source_request_id="legacy",
                model_input=CompletionInput("old"),
                input_kind=CanonicalInputKind.COMPLETION,
                source_order=0,
            ),
        ),
        journal=PreparationJournal(counts={"canonical": 1}),
    )
    cache.store({}, "legacy", 1, legacy_prepared)

    legacy_hit = cache.lookup({}, "legacy", 1)
    assert legacy_hit.status == "hit"
    assert legacy_hit.reference.schema_version == "canonical-workload-v1"
    assert legacy_hit.reference.record_format == "jsonl"
    assert tuple(CanonicalRecordStore.open_records(legacy_hit.reference))[0].source_request_id == (
        "legacy"
    )


def test_legacy_store_persists_only_the_bounded_rejection_sample(tmp_path):
    from perf_benchmark.datasets.preparation import NormalizationRejection

    journal = PreparationJournal()
    for ordinal in range(250):
        journal.reject(
            NormalizationRejection(f"source:{ordinal}", "invalid", "rejected")
        )

    prepared = CanonicalRecordStore.publish(
        tmp_path / "legacy-prepared",
        records=(
            CanonicalWorkloadRecord(
                source_request_id="legacy",
                model_input=CompletionInput("old"),
                input_kind=CanonicalInputKind.COMPLETION,
                source_order=0,
            ),
        ),
        journal=journal,
    )

    assert len(CanonicalRecordStore.open_journal(prepared).rejections) == 100
