from __future__ import annotations

import json
from dataclasses import replace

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


def test_independent_candidate_migration_preserves_the_legacy_session_path(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(_row("one")) + "\n", encoding="utf-8")
    route = replace(
        resolve_source_route(loader="local-json", profile="openai-messages"),
        unit_kind="session",
    )

    prepared = DatasetPreparer(tmp_path / "work").prepare_source(source, route)

    assert prepared.schema_version == "canonical-workload-v1"
    assert prepared.record_format == "jsonl"
    assert tuple(CanonicalRecordStore.open_records(prepared))[0].source_request_id == "one"
    assert not (prepared.location / PreparedDatasetStore.DATABASE_NAME).exists()
