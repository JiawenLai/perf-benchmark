from __future__ import annotations

from pathlib import Path

from perf_benchmark.datasets.preparation import CanonicalRecordStore, CompletionInput, CanonicalInputKind, CanonicalWorkloadRecord, PreparationJournal
from perf_benchmark.datasets.preparation.cache import PreparedDatasetCache


def _publish(path: Path):
    return CanonicalRecordStore.publish(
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
    assert tuple(CanonicalRecordStore.open_records(hit.reference))[0].source_request_id == "one"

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
