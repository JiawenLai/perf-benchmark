from __future__ import annotations

from pathlib import Path
import json

import pytest

from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.preparation import (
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
                request_projection_id="one",
                model_input=CompletionInput("hello"),
                input_kind=CanonicalInputKind.COMPLETION,
                source_order=0,
            ),
        ),
        journal=PreparationJournal(counts={"source_rows": 1}),
    )


def test_cache_key_uses_preparation_inputs_without_fingerprinting_source_content(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    prepared = _publish(tmp_path / "prepared")

    first = cache.lookup({"input_kind": "chat"}, "owner/name", 7, None)
    assert first.status == "miss"
    cache.store({"input_kind": "chat"}, "owner/name", 7, None, prepared)
    hit = cache.lookup({"input_kind": "chat"}, "owner/name", 7, None)
    assert hit.status == "hit"
    assert hit.reference is not None
    assert tuple(PreparedDatasetStore.open_records(hit.reference))[0].source_request_id == "one"

    assert cache.lookup({"input_kind": "completion"}, "owner/name", 7, None).status == "miss"
    assert cache.lookup({"input_kind": "chat"}, "other/name", 7, None).status == "miss"
    assert cache.lookup({"input_kind": "chat"}, "owner/name", 8, None).status == "miss"

    source = tmp_path / "source.jsonl"
    source.write_text("first", encoding="utf-8")
    first_key = cache.key({}, str(source), 1, None)
    source.write_text("second", encoding="utf-8")
    assert cache.key({}, str(source), 1, None) == first_key
    assert cache.key(
        {"unit_kind": "independent", "generation": None}, "owner/name", 7, None
    ) == cache.key(
        {"unit_kind": "session", "generation": None}, "owner/name", 7, None
    )


def test_cache_rejects_an_artifact_identity_mismatch(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    prepared = _publish(tmp_path / "prepared")
    cache.store({}, "candidate", 1, None, prepared)
    key = cache.key({}, "candidate", 1, None)
    metadata = cache.root / key / PreparedDatasetStore.METADATA_NAME
    payload = json.loads(metadata.read_text(encoding="utf-8"))
    payload["artifact_identity"] = "tampered"
    metadata.write_text(json.dumps(payload), encoding="utf-8")

    assert cache.lookup({}, "candidate", 1, None).status == "miss"
    assert not (cache.root / key).exists()


def test_cache_removes_a_non_directory_entry_before_rebuilding(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    key = cache.key({}, "candidate", 1, None)
    cache.root.mkdir()
    (cache.root / key).write_text("invalid", encoding="utf-8")

    assert cache.lookup({}, "candidate", 1, None).status == "miss"
    assert not (cache.root / key).exists()


def test_cache_bypass_and_cleanup_are_observable(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    prepared = _publish(tmp_path / "prepared")
    cache.store({}, "local.jsonl", 1, None, prepared)

    assert cache.lookup({}, "local.jsonl", 1, None, bypass=True).status == "bypass"
    assert cache.cleanup() == 1
    assert cache.lookup({}, "local.jsonl", 1, None).status == "miss"


def test_cache_stores_only_complete_prepared_dataset_artifacts(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    prepared = _publish(tmp_path / "prepared")

    key = cache.store({}, "local.jsonl", 1, None, prepared)

    assert {path.name for path in (cache.root / key).iterdir()} == set(
        PreparedDatasetStore.ARTIFACT_NAMES
    )


def test_dataset_config_rejects_retired_cache_lifecycle_settings(tmp_path):
    values = {
        "path": tmp_path / "source.jsonl",
        "profile": "openai-messages",
        "work_dir": tmp_path / "work",
    }

    with pytest.raises(ValueError, match="cache_ttl_hours"):
        DatasetConfig(**values, cache_ttl_hours=12)
    with pytest.raises(ValueError, match="max_work_db_bytes"):
        DatasetConfig(**values, max_work_db_bytes=1_000_000)

    assert "cache_ttl_hours" not in DatasetConfig(**values).model_dump()
    assert "max_work_db_bytes" not in DatasetConfig(**values).model_dump()


def test_cache_ignores_retired_prepared_dataset_formats(tmp_path):
    cache = PreparedDatasetCache(tmp_path / "cache")
    prepared = _publish(tmp_path / "prepared")
    cache.store({}, "candidate", 1, None, prepared)

    candidate_hit = cache.lookup({}, "candidate", 1, None)
    assert candidate_hit.status == "hit"
    assert candidate_hit.reference.schema_version == "canonical-workload-v6"
    assert candidate_hit.reference.record_format == "parquet"

    legacy_key = cache.key({}, "legacy", 1, None)
    legacy = cache.root / legacy_key
    legacy.mkdir(parents=True)
    (legacy / "records.jsonl").write_text("", encoding="utf-8")
    (legacy / "preparation-journal.json").write_text("{}", encoding="utf-8")

    legacy_lookup = cache.lookup({}, "legacy", 1, None)
    assert legacy_lookup.status == "miss"
    assert legacy_lookup.reference is None
