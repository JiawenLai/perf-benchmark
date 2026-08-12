from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from perf_benchmark.core.models import (
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    Message,
    RerankInput,
    TextPart,
    WorkloadView,
)
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
    MediaLocator,
    NormalizationRejection,
    PreparationJournal,
    PreparedDatasetRef,
    PreparedDatasetStore,
    ToolCall,
    ToolDefinition,
    record_from_json,
    record_to_json,
)
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction


@pytest.mark.parametrize(
    "model_input,input_kind",
    [
        (
            ChatInput(
                messages=(
                    Message("system", "Answer exactly."),
                    Message(
                        "user",
                        (
                            TextPart("inspect "),
                            MediaLocator(
                                kind="image",
                                uri="source://images/7",
                                mime_type="image/png",
                                identity="image-7",
                                size_bytes=41,
                            ),
                        ),
                    ),
                ),
                tools=(
                    ToolDefinition(
                        name="lookup",
                        payload={"type": "function", "description": "Lookup"},
                    ).as_mapping(),
                ),
            ),
            CanonicalInputKind.CHAT,
        ),
        (CompletionInput("Complete this"), CanonicalInputKind.COMPLETION),
        (EmbeddingInput(("one", "two")), CanonicalInputKind.EMBEDDING),
        (RerankInput("query", ("first", "second")), CanonicalInputKind.RERANK),
    ],
)
def test_canonical_record_json_round_trip_is_lossless(model_input, input_kind):
    record = CanonicalWorkloadRecord(
        source_request_id="request-7",
        model_input=model_input,
        input_kind=input_kind,
        source_order=7,
        user_key="user-1",
        conversation_key="conversation-2",
        turn_ordinal=1,
        source_created_at=datetime(2026, 8, 7, 10, 30, tzinfo=timezone.utc),
        source_completed_at=datetime(2026, 8, 7, 10, 31, tzinfo=timezone.utc),
        historical_usage=HistoricalTokenUsage(prompt_tokens=13, completion_tokens=5),
        prepared_input_token_count=14,
        requested_output_limit=32,
        historical_response={"finish_reason": "stop", "content": "done"},
        tool_calls=(
            ToolCall(
                call_id="call-1",
                name="lookup",
                arguments={"key": "value"},
                result={"value": 3},
            ),
        ),
        metadata={"organization": "benchmark"},
    )

    assert record_from_json(record_to_json(record)) == record


def test_prepared_dataset_ref_reopens_records_and_journal_independently(tmp_path):
    record = CanonicalWorkloadRecord(
        source_request_id="request-1",
        request_projection_id="request-1",
        model_input=CompletionInput("hello"),
        input_kind=CanonicalInputKind.COMPLETION,
        source_order=0,
    )
    journal = PreparationJournal()
    journal.record_count("source_rows", 2)
    journal.record_count("accepted_canonical_records", 1)
    journal.record_count("rejected_records", 1)
    journal.reject(
        NormalizationRejection(
            source_ref="data.jsonl:2",
            code="filtered-empty-input",
            message="input was empty",
        )
    )
    journal.diagnostic("route", "source")

    prepared_ref = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=(record,),
        journal=journal,
        construction=WorkloadConstruction(WorkloadView.REQUEST),
    )

    assert prepared_ref.location == (tmp_path / "prepared").resolve()
    assert prepared_ref.schema_version == "canonical-workload-v5"
    assert prepared_ref.record_format == "parquet"
    assert PreparedDatasetStore.reference(prepared_ref.location) == prepared_ref
    assert tuple(PreparedDatasetStore.open_records(prepared_ref)) == (record,)

    reopened_journal = PreparedDatasetStore.open_journal(prepared_ref)
    assert reopened_journal.counts == {
        "accepted_canonical_records": 1,
        "executable_session_population": 0,
        "rejected_records": 1,
        "request_projection_candidates": 1,
        "source_rows": 2,
        "source_session_population": 0,
    }
    assert reopened_journal.diagnostics == {"route": "source"}
    assert reopened_journal.rejections == (
        NormalizationRejection(
            source_ref="data.jsonl:2",
            code="filtered-empty-input",
            message="input was empty",
        ),
    )


def test_prepared_dataset_rejects_a_reference_with_the_wrong_artifact_identity(tmp_path):
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=(
            CanonicalWorkloadRecord(
                source_request_id="request-1",
                request_projection_id="request-1",
                model_input=CompletionInput("hello"),
                input_kind=CanonicalInputKind.COMPLETION,
                source_order=0,
            ),
        ),
        journal=PreparationJournal(counts={"source_rows": 1}),
        construction=WorkloadConstruction(WorkloadView.REQUEST),
    )
    mismatched = PreparedDatasetRef(
        prepared.location,
        schema_version="canonical-workload-v1",
        record_format="jsonl",
    )

    with pytest.raises(ValueError, match="identity mismatch"):
        tuple(PreparedDatasetStore.open_records(mismatched))


def test_prepared_dataset_reopens_the_frozen_session_view(tmp_path):
    start = datetime(2026, 8, 7, 10, tzinfo=timezone.utc)
    records = tuple(
        CanonicalWorkloadRecord(
            source_request_id=request_id,
            model_input=ChatInput((Message("user", request_id),)),
            input_kind=CanonicalInputKind.CHAT,
            source_order=order,
            user_key="user",
            session_key="session" if order < 2 else "other-session",
            turn_ordinal=order if order < 2 else 0,
            source_created_at=created_at,
        )
        for request_id, order, created_at in (
            ("first", 0, start),
            ("second", 1, start + timedelta(seconds=5)),
            ("third", 2, start + timedelta(seconds=30)),
        )
    )
    construction = WorkloadConstruction(WorkloadView.SESSION)

    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=records,
        journal=PreparationJournal(counts={"source_rows": 3}),
        construction=construction,
    )

    assert PreparedDatasetStore.open_construction(prepared) == construction
    assert [
        candidate.record_ids
        for candidate in PreparedDatasetStore.open_candidates(prepared)
    ] == [("first", "second"), ("third",)]


def test_failed_republication_preserves_the_previous_prepared_dataset(tmp_path, monkeypatch):
    target = tmp_path / "prepared"
    previous = CanonicalWorkloadRecord(
        source_request_id="previous",
        model_input=CompletionInput("old"),
        input_kind=CanonicalInputKind.COMPLETION,
        source_order=0,
    )
    prepared = PreparedDatasetStore.publish(
        target,
        records=(previous,),
        journal=PreparationJournal(counts={"source_rows": 1}),
        construction=WorkloadConstruction(WorkloadView.REQUEST),
    )

    def fail_replace(source, destination):
        raise OSError("replacement failed")

    monkeypatch.setattr("perf_benchmark.datasets.preparation.os.replace", fail_replace)
    with pytest.raises(OSError, match="replacement failed"):
        PreparedDatasetStore.publish(
            target,
            records=(
                CanonicalWorkloadRecord(
                    source_request_id="replacement",
                    model_input=CompletionInput("new"),
                    input_kind=CanonicalInputKind.COMPLETION,
                    source_order=0,
                ),
            ),
            journal=PreparationJournal(counts={"source_rows": 1}),
            construction=WorkloadConstruction(WorkloadView.REQUEST),
        )

    assert tuple(PreparedDatasetStore.open_records(prepared)) == (previous,)
