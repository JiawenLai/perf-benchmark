from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
)
from perf_benchmark.datasets.preparation.construction import (
    ConversationKeyPartition,
    UserIdleGapPartition,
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
    candidates = WorkloadConstructor().construct(
        (_record("second", 2), _record("first", 1)),
        unit_kind=WorkloadUnitKind.INDEPENDENT,
    )

    assert [candidate.candidate_id for candidate in candidates] == ["first", "second"]
    assert [candidate.record_ids for candidate in candidates] == [("first",), ("second",)]


def test_explicit_conversation_partition_requires_keys_and_coherent_ordinals():
    records = (
        _record("c1-1", 1, conversation_key="c1", turn_ordinal=1),
        _record("c1-0", 0, conversation_key="c1", turn_ordinal=0),
    )

    candidates = WorkloadConstructor().construct(
        records,
        unit_kind=WorkloadUnitKind.SESSION,
        partition=ConversationKeyPartition(),
    )

    assert len(candidates) == 1
    assert candidates[0].candidate_id == "c1"
    assert candidates[0].record_ids == ("c1-0", "c1-1")
    assert candidates[0].turn_count == 2

    with pytest.raises(ValueError, match="Conversation Key"):
        WorkloadConstructor().construct(
            (_record("missing", 0, turn_ordinal=0),),
            unit_kind=WorkloadUnitKind.SESSION,
            partition=ConversationKeyPartition(),
        )


def test_user_idle_gap_partition_requires_user_and_time_and_splits_sessions():
    start = datetime(2026, 8, 7, 10, tzinfo=timezone.utc)
    records = (
        _record("one", 0, user_key="u1", created_at=start),
        _record("two", 1, user_key="u1", created_at=start + timedelta(seconds=5)),
        _record("three", 2, user_key="u1", created_at=start + timedelta(seconds=30)),
    )

    candidates = WorkloadConstructor().construct(
        records,
        unit_kind=WorkloadUnitKind.SESSION,
        partition=UserIdleGapPartition(idle_gap=timedelta(seconds=10)),
    )

    assert [candidate.record_ids for candidate in candidates] == [("one", "two"), ("three",)]

    with pytest.raises(ValueError, match="User Key and source timestamp"):
        WorkloadConstructor().construct(
            (_record("missing", 0, user_key="u1"),),
            unit_kind=WorkloadUnitKind.SESSION,
            partition=UserIdleGapPartition(idle_gap=timedelta(seconds=10)),
        )


def test_generated_session_membership_is_validated_without_repartitioning():
    records = (
        _record("generated-0", 0, conversation_key="generated", turn_ordinal=0, generated_session=True),
        _record("generated-1", 1, conversation_key="generated", turn_ordinal=1, generated_session=True),
    )

    candidates = WorkloadConstructor().construct(
        records,
        unit_kind=WorkloadUnitKind.SESSION,
    )

    assert [candidate.candidate_id for candidate in candidates] == ["generated"]
    assert candidates[0].record_ids == ("generated-0", "generated-1")
