from __future__ import annotations

import json

import pytest

from perf_benchmark.datasets.preparation import CanonicalRecordStore, PreparedDatasetStore
from perf_benchmark.datasets.preparation.preparer import DatasetPreparer
from perf_benchmark.datasets.preparation.routes import resolve_source_route


def _row(request_id: str, *, content: str = "hello") -> dict[str, object]:
    return {
        "id": request_id,
        "messages": [{"role": "user", "content": content}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        "token_name": "user-1",
        "created": "2026-08-07T10:30:00+00:00",
    }


def test_source_route_publishes_only_canonical_records_and_preparation_facts(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        "\n".join(json.dumps(_row(request_id)) for request_id in ("first", "second"))
        + "\n",
        encoding="utf-8",
    )
    route = resolve_source_route(loader="local-json", profile="openai-messages")

    prepared = DatasetPreparer(tmp_path / "work").prepare_source(source, route)
    source.unlink()

    records = tuple(PreparedDatasetStore.open_records(prepared))
    assert [record.source_request_id for record in records] == ["first", "second"]
    assert [record.source_order for record in records] == [0, 1]
    assert all("source.jsonl" not in repr(record.model_input) for record in records)
    candidates = tuple(PreparedDatasetStore.open_candidates(prepared))
    assert [candidate.candidate_id for candidate in candidates] == ["first", "second"]
    assert [candidate.record_ids for candidate in candidates] == [("first",), ("second",)]
    assert [
        record.source_request_id
        for record in PreparedDatasetStore.open_candidate_records(prepared, "second")
    ] == ["second"]

    journal = PreparedDatasetStore.open_journal(prepared)
    assert journal.counts == {"loaded": 2, "canonical": 2, "rejected": 0}
    assert journal.diagnostics["route"] == "source"
    assert journal.diagnostics["loader"] == "local-json@1"
    assert journal.diagnostics["profile"] == "openai-messages@1"


def test_invalid_record_outside_later_selection_still_fails_full_scope_preparation(
    tmp_path,
):
    source = tmp_path / "source.jsonl"
    source.write_text(
        "\n".join(
            json.dumps(_row(request_id))
            for request_id in ("later-top-one", "duplicate", "duplicate")
        )
        + "\n",
        encoding="utf-8",
    )
    destination = tmp_path / "work" / "prepared"

    with pytest.raises(ValueError, match="duplicate source request identity"):
        DatasetPreparer(tmp_path / "work").prepare_source(
            source,
            resolve_source_route(loader="local-json", profile="openai-messages"),
            destination=destination,
        )

    assert not destination.exists()


def test_dataset_preparer_derives_and_executes_route_from_strict_configuration(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(_row("one")) + "\n", encoding="utf-8")

    from perf_benchmark.datasets.preparation.configuration import DatasetPreparationConfig

    prepared = DatasetPreparer(tmp_path / "work").prepare(
        DatasetPreparationConfig(
            path=source,
            unit_kind="independent",
            work_dir=tmp_path / "work",
        )
    )

    assert tuple(CanonicalRecordStore.open_records(prepared))[0].source_request_id == "one"


def test_dataset_preparer_reuses_cache_only_after_profile_detection(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(_row("one")) + "\n", encoding="utf-8")
    from perf_benchmark.datasets.preparation.configuration import DatasetPreparationConfig

    config = DatasetPreparationConfig(
        path=source,
        unit_kind="independent",
        work_dir=tmp_path / "work",
    )
    preparer = DatasetPreparer(tmp_path / "work")

    first = preparer.prepare(config)
    first_journal = CanonicalRecordStore.open_journal(first)
    assert first_journal.diagnostics["cache"] == "miss"
    matched = [
        fact.profile_identity
        for fact in first_journal.profile_detections
        if fact.conclusion == "match"
    ]
    assert matched == ["openai-messages@1"]
    assert all(fact.evidence for fact in first_journal.profile_detections)

    second = preparer.prepare(config)
    second_journal = CanonicalRecordStore.open_journal(second)
    assert second_journal.diagnostics["cache"] == "hit"
    assert second_journal.profile_detections == first_journal.profile_detections
    assert [record.source_request_id for record in CanonicalRecordStore.open_records(second)] == [
        "one"
    ]

    source.write_text(json.dumps({"unrecognized": True}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="profile auto-detection"):
        preparer.prepare(config)


def test_preparation_store_persists_all_rejections_with_a_bounded_journal_sample(tmp_path):
    from perf_benchmark.datasets.preparation import (
        CanonicalInputKind,
        CanonicalWorkloadRecord,
        CompletionInput,
        NormalizationRejection,
        PreparationJournal,
    )

    journal = PreparationJournal()
    for ordinal in range(250):
        journal.reject(NormalizationRejection(f"source:{ordinal}", "filtered", "intentional"))
    journal.record_count("rejected", 250)
    prepared = CanonicalRecordStore.publish(
        tmp_path / "facts",
        records=(
            CanonicalWorkloadRecord(
                "kept",
                CompletionInput("hello"),
                CanonicalInputKind.COMPLETION,
                0,
            ),
        ),
        journal=journal,
    )

    opened = CanonicalRecordStore.open_journal(prepared)
    assert len(opened.rejections) == 100
    assert len(tuple(CanonicalRecordStore.iter_rejections(prepared))) == 250
    assert (prepared.location / "prepared.sqlite3").is_file()
