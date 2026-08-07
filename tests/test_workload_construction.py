from __future__ import annotations

import itertools
import tracemalloc
from datetime import datetime, timedelta, timezone

import pytest

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    PreparationJournal,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.construction import (
    ConversationKeyPartition,
    UserIdleGapPartition,
    WorkloadConstruction,
    WorkloadConstructor,
    WorkloadUnitKind,
)


def _record(
    request_id: str,
    order: int,
    *,
    conversation_key: str | None = None,
    user_key: str | None = None,
    created_at: datetime | None = None,
    turn_ordinal: int | None = None,
    generated_session: bool = False,
) -> CanonicalWorkloadRecord:
    return CanonicalWorkloadRecord(
        source_request_id=request_id,
        model_input=ChatInput((Message("user", request_id),)),
        input_kind=CanonicalInputKind.CHAT,
        source_order=order,
        conversation_key=conversation_key,
        user_key=user_key,
        source_created_at=created_at,
        turn_ordinal=turn_ordinal,
        generated_session=generated_session,
    )


def test_independent_construction_produces_complete_candidates_in_source_order():
    candidates = tuple(
        WorkloadConstructor().iter_construct(
            (_record("second", 2), _record("first", 1)),
            unit_kind=WorkloadUnitKind.INDEPENDENT,
        )
    )

    assert [candidate.candidate_id for candidate in candidates] == ["first", "second"]
    assert [candidate.record_ids for candidate in candidates] == [("first",), ("second",)]


def test_explicit_conversation_partition_requires_keys_and_coherent_ordinals():
    records = (
        _record("c1-1", 1, conversation_key="c1", turn_ordinal=1),
        _record("c1-0", 0, conversation_key="c1", turn_ordinal=0),
    )

    candidates = tuple(
        WorkloadConstructor().iter_construct(
            records,
            unit_kind=WorkloadUnitKind.SESSION,
            partition=ConversationKeyPartition(),
        )
    )

    assert len(candidates) == 1
    assert candidates[0].candidate_id == "c1"
    assert candidates[0].record_ids == ("c1-0", "c1-1")
    assert candidates[0].turn_count == 2

    with pytest.raises(ValueError, match="Conversation Key"):
        tuple(
            WorkloadConstructor().iter_construct(
                (_record("missing", 0, turn_ordinal=0),),
                unit_kind=WorkloadUnitKind.SESSION,
                partition=ConversationKeyPartition(),
            )
        )


def test_user_idle_gap_partition_requires_user_and_time_and_splits_sessions():
    start = datetime(2026, 8, 7, 10, tzinfo=timezone.utc)
    records = (
        _record("one", 0, user_key="u1", created_at=start),
        _record("two", 1, user_key="u1", created_at=start + timedelta(seconds=5)),
        _record("three", 2, user_key="u1", created_at=start + timedelta(seconds=30)),
    )

    candidates = tuple(
        WorkloadConstructor().iter_construct(
            records,
            unit_kind=WorkloadUnitKind.SESSION,
            partition=UserIdleGapPartition(idle_gap=timedelta(seconds=10)),
        )
    )

    assert [candidate.record_ids for candidate in candidates] == [("one", "two"), ("three",)]

    with pytest.raises(ValueError, match="User Key and source timestamp"):
        tuple(
            WorkloadConstructor().iter_construct(
                (_record("missing", 0, user_key="u1"),),
                unit_kind=WorkloadUnitKind.SESSION,
                partition=UserIdleGapPartition(idle_gap=timedelta(seconds=10)),
            )
        )


def test_generated_session_membership_is_validated_without_repartitioning():
    records = (
        _record("generated-0", 0, conversation_key="generated", turn_ordinal=0, generated_session=True),
        _record("generated-1", 1, conversation_key="generated", turn_ordinal=1, generated_session=True),
    )

    candidates = tuple(
        WorkloadConstructor().iter_construct(
            records,
            unit_kind=WorkloadUnitKind.SESSION,
        )
    )

    assert [candidate.candidate_id for candidate in candidates] == ["generated"]
    assert candidates[0].record_ids == ("generated-0", "generated-1")


def test_prepared_dataset_keeps_one_large_session_membership_memory_bounded(tmp_path):
    payload = "x" * 4096

    def records():
        for ordinal in range(10_000):
            yield CanonicalWorkloadRecord(
                source_request_id=f"turn-{ordinal}",
                model_input=ChatInput((Message("user", payload),)),
                input_kind=CanonicalInputKind.CHAT,
                source_order=ordinal,
                conversation_key="one-large-session",
                turn_ordinal=ordinal,
            )

    tracemalloc.start()
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=records(),
        journal=PreparationJournal(counts={"canonical": 10_000}),
        construction=WorkloadConstruction(
            WorkloadUnitKind.SESSION,
            ConversationKeyPartition(),
        ),
    )
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    candidate = next(PreparedDatasetStore.open_candidates(prepared))
    first_records = tuple(
        itertools.islice(
            PreparedDatasetStore.open_candidate_records(prepared, candidate.candidate_id), 2
        )
    )
    assert candidate.turn_count == 10_000
    assert [record.source_request_id for record in first_records] == ["turn-0", "turn-1"]
    assert peak_bytes < 20 * 1024 * 1024
