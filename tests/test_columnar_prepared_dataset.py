from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from perf_benchmark.core.models import ChatInput, Message, WorkloadView
from perf_benchmark.datasets.path_index import iter_disk_sorted_files
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    NormalizationRejection,
    PreparationJournal,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction


def _record(
    source_request_id: str,
    source_order: int,
    *,
    request_projection_id: str | None,
    session_key: str | None = None,
    turn_ordinal: int | None = None,
) -> CanonicalWorkloadRecord:
    return CanonicalWorkloadRecord(
        source_request_id=source_request_id,
        model_input=ChatInput((Message("user", source_request_id),)),
        input_kind=CanonicalInputKind.CHAT,
        source_order=source_order,
        request_projection_id=request_projection_id,
        session_key=session_key,
        turn_ordinal=turn_ordinal,
    )


def test_prepared_dataset_publishes_only_the_columnar_contract_and_queries_relations(
    tmp_path: Path,
) -> None:
    journal = PreparationJournal()
    journal.record_count("source_rows", 3)
    journal.record_count("accepted_canonical_records", 3)
    journal.record_count("rejected_records", 0)
    construction = WorkloadConstruction(WorkloadView.REQUEST)
    session_construction = WorkloadConstruction(WorkloadView.SESSION)
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=(
            _record("turn-1", 0, request_projection_id=None, session_key="session", turn_ordinal=0),
            _record("turn-2", 1, request_projection_id="request", session_key="session", turn_ordinal=1),
            _record("solo", 2, request_projection_id="solo"),
        ),
        journal=journal,
        memory_budget_mb=64,
    )

    assert {path.name for path in prepared.location.iterdir()} == {
        "canonical_records.parquet",
        "normalization_rejections.parquet",
        "metadata.json",
    }
    assert [candidate.candidate_id for candidate in PreparedDatasetStore.open_candidates(prepared, construction)] == [
        "request",
        "solo",
    ]
    assert [
        record.source_request_id
        for record in PreparedDatasetStore.open_candidate_records(
            prepared, construction, "request"
        )
    ] == ["turn-2"]
    assert [
        candidate.candidate_id
        for candidate in PreparedDatasetStore.open_candidates(
            prepared, session_construction
        )
    ] == ["session"]

    metadata = json.loads((prepared.location / "metadata.json").read_text(encoding="utf-8"))
    assert "construction" not in metadata
    assert "workload_view" not in metadata
    assert metadata["counts"] == {
        "accepted_canonical_records": 3,
        "executable_session_population": 1,
        "rejected_records": 0,
        "request_projection_candidates": 2,
        "source_rows": 3,
        "source_session_population": 1,
    }


def test_rejections_are_batched_without_sqlite_or_payload_fields(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="perf_benchmark.datasets.preparation.parquet_store")
    journal = PreparationJournal(work_dir=tmp_path, batch_rows=7)
    for ordinal in range(25):
        journal.reject(
            NormalizationRejection(
                source_ref=f"source:{ordinal}",
                profile_identity="profile@1",
                code="filtered",
                message="intentional filter",
            )
        )
    journal.record_count("source_rows", 25)
    journal.record_count("accepted_canonical_records", 0)
    journal.record_count("rejected_records", 25)

    assert len(journal.rejections) == 25
    assert not tuple(tmp_path.rglob("*.sqlite*"))
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=(),
        journal=journal,
        memory_budget_mb=64,
    )

    assert len(tuple(PreparedDatasetStore.iter_rejections(prepared))) == 25
    assert not tuple(tmp_path.rglob("*.sqlite*"))
    assert not tuple(tmp_path.glob(".preparation-rejections-*"))
    metadata = json.loads((prepared.location / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["rejection_counts"] == {"filtered": 25}
    assert "source_rows=25 accepted_canonical_records=0 rejected_records=25" in caplog.text
    assert 'rejection_counts={"filtered":25}' in caplog.text


def test_rejection_journal_preserves_constructor_values_and_repeatable_reads(tmp_path: Path) -> None:
    values = tuple(
        NormalizationRejection(f"source:{index}", "filtered", "reason", "profile@1")
        for index in range(125)
    )
    journal = PreparationJournal(rejections=values, work_dir=tmp_path, batch_rows=7)

    assert journal.rejection_counts == {"filtered": 125}
    assert len(journal.rejections) == journal.REJECTION_SAMPLE_LIMIT
    assert tuple(journal.iter_rejections()) == values
    assert tuple(journal.iter_rejections()) == values
    journal.close()
    assert not tuple(tmp_path.glob(".preparation-rejections-*"))


def test_open_journal_reuses_published_sample_without_new_rejection_scratch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=(),
        journal=PreparationJournal(
            rejections=(
                NormalizationRejection("source:1", "filtered", "reason", "profile@1"),
            ),
            work_dir=tmp_path,
        ),
    )

    def unexpected_scratch(*_args, **_kwargs):
        raise AssertionError("reopening published journal must not create rejection scratch")

    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.tempfile.mkstemp", unexpected_scratch
    )
    expected = (
        NormalizationRejection("source:1", "filtered", "reason", "profile@1"),
    )
    assert tuple(PreparedDatasetStore.iter_rejections(prepared)) == expected
    assert tuple(PreparedDatasetStore.iter_rejections(prepared)) == expected
    reopened = PreparedDatasetStore.open_journal(prepared)

    assert reopened.rejections == expected
    assert reopened.rejection_counts == {"filtered": 1}


def test_source_discovery_uses_task_local_duckdb_and_cleans_up_after_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "source"
    scratch = tmp_path / "scratch"
    root.mkdir()
    scratch.mkdir()
    for name in ("turn-10.json", "turn-2.json", "plain.json"):
        (root / name).touch()

    assert [path.name for path in iter_disk_sorted_files(root, scratch_dir=scratch)] == [
        "turn-2.json",
        "turn-10.json",
        "plain.json",
    ]
    assert tuple(scratch.iterdir()) == ()

    cancelled = iter_disk_sorted_files(root, scratch_dir=scratch)
    assert next(cancelled).name == "turn-2.json"
    cancelled.close()
    assert tuple(scratch.iterdir()) == ()

    original = Path.relative_to

    def fail_relative_to(self: Path, other: Path) -> Path:
        if self.name == "turn-10.json":
            raise RuntimeError("discovery failed")
        return original(self, other)

    monkeypatch.setattr(Path, "relative_to", fail_relative_to)
    with pytest.raises(RuntimeError, match="discovery failed"):
        tuple(iter_disk_sorted_files(root, scratch_dir=scratch))
    assert tuple(scratch.iterdir()) == ()


def test_source_discovery_cleans_scratch_when_duckdb_connect_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "source"
    scratch = tmp_path / "scratch"
    root.mkdir()
    scratch.mkdir()

    def fail_connect(_path):
        raise RuntimeError("connect failed")

    monkeypatch.setattr("perf_benchmark.datasets.path_index.duckdb.connect", fail_connect)

    with pytest.raises(RuntimeError, match="connect failed"):
        tuple(iter_disk_sorted_files(root, scratch_dir=scratch))
    assert tuple(scratch.iterdir()) == ()
