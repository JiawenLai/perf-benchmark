from __future__ import annotations

import itertools
import tracemalloc
from datetime import datetime

import pytest

from perf_benchmark.core.models import ChatInput, Message, WorkloadView
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    PreparationJournal,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.construction import (
    WorkloadConstruction,
    WorkloadConstructor,
    WorkloadConstructionRequest,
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
    request_projection_id: str | None = None,
    session_key: str | None = None,
) -> CanonicalWorkloadRecord:
    return CanonicalWorkloadRecord(
        source_request_id=request_id,
        model_input=ChatInput((Message("user", request_id),)),
        input_kind=CanonicalInputKind.CHAT,
        source_order=order,
        request_projection_id=request_projection_id,
        session_key=session_key,
        conversation_key=conversation_key,
        user_key=user_key,
        source_created_at=created_at,
        turn_ordinal=turn_ordinal,
        generated_session=generated_session,
    )


def test_independent_construction_produces_complete_candidates_in_source_order():
    candidates = tuple(
        WorkloadConstructor().iter_construct(
            (
                _record("second", 2, request_projection_id="second"),
                _record("first", 1, request_projection_id="first"),
            ),
            unit_kind=WorkloadUnitKind.INDEPENDENT,
        )
    )

    assert [candidate.candidate_id for candidate in candidates] == ["first", "second"]
    assert [candidate.record_ids for candidate in candidates] == [("first",), ("second",)]


def test_materialization_request_freezes_candidates_and_records():
    record = _record("one", 0, request_projection_id="one")
    candidate = next(
        WorkloadConstruction(WorkloadView.REQUEST).iter_construct((record,))
    )
    records = {record.source_request_id: record}
    request = WorkloadConstructionRequest((candidate,), records)
    records.clear()

    assert request.candidates == (candidate,)
    assert tuple(request.records) == ("one",)
    with pytest.raises(TypeError):
        request.records["two"] = record  # type: ignore[index]


def test_materialization_validates_every_candidate_before_publishing_units():
    first = _record("first", 0, request_projection_id="first")
    second = _record("second", 1, request_projection_id="second")
    construction = WorkloadConstruction(WorkloadView.REQUEST)
    candidates = tuple(construction.iter_construct((first, second)))
    malformed = candidates[1].__class__(
        candidate_id="second",
        workload_view=WorkloadView.REQUEST,
        input_kind=CanonicalInputKind.CHAT,
        record_ids=("missing",),
        source_order=1,
        turn_count=1,
        construction_identity=construction.identity,
    )

    with pytest.raises(ValueError, match="missing canonical record"):
        construction.materialize_request(
            WorkloadConstructionRequest(
                (candidates[0], malformed),
                {first.source_request_id: first, second.source_request_id: second},
            )
        )


def test_request_view_rejects_duplicate_projection_identity():
    records = (
        _record("first", 0, request_projection_id="projection"),
        _record("second", 1, request_projection_id="projection"),
    )

    with pytest.raises(ValueError, match="duplicate Request Projection identity"):
        tuple(WorkloadConstruction(WorkloadView.REQUEST).iter_construct(records))


def test_session_constructor_requires_explicit_membership_mode():
    records = (
        _record("c1-1", 1, conversation_key="ignored", session_key="c1", turn_ordinal=1),
        _record("c1-0", 0, conversation_key="ignored", session_key="c1", turn_ordinal=0),
    )

    candidates = tuple(
        WorkloadConstructor().iter_construct(
            records,
            unit_kind=WorkloadUnitKind.SESSION,
            explicit_membership=True,
        )
    )

    assert len(candidates) == 1
    assert candidates[0].candidate_id == "c1"
    assert candidates[0].record_ids == ("c1-0", "c1-1")
    assert candidates[0].turn_count == 2

    with pytest.raises(ValueError, match="explicit Session Membership"):
        tuple(
            WorkloadConstructor().iter_construct(
                (_record("missing", 0, turn_ordinal=0),),
                unit_kind=WorkloadUnitKind.SESSION,
                explicit_membership=True,
            )
        )


def test_generated_session_uses_explicit_session_membership():
    records = (
        _record(
            "generated-0",
            0,
            conversation_key="ignored",
            session_key="generated",
            turn_ordinal=0,
            generated_session=True,
        ),
        _record(
            "generated-1",
            1,
            conversation_key="ignored",
            session_key="generated",
            turn_ordinal=1,
            generated_session=True,
        ),
    )
    candidates = tuple(
        WorkloadConstruction(WorkloadView.SESSION).iter_construct(records)
    )

    assert [candidate.candidate_id for candidate in candidates] == ["generated"]
    assert candidates[0].record_ids == ("generated-0", "generated-1")


def test_session_membership_does_not_infer_from_user_key():
    """Explicit Session Membership is authoritative, even across user keys."""
    records = (
        _record(
            "turn-0", 0, session_key="declared", turn_ordinal=0, user_key="user-a"
        ),
        _record(
            "turn-1", 1, session_key="declared", turn_ordinal=1, user_key="user-b"
        ),
    )

    candidates = tuple(WorkloadConstruction(WorkloadView.SESSION).iter_construct(records))

    assert len(candidates) == 1
    assert candidates[0].candidate_id == "declared"
    assert candidates[0].record_ids == ("turn-0", "turn-1")


def test_request_view_uses_only_explicit_projection_identity():
    records = (
        _record(
            "interior", 0, session_key="source-session", turn_ordinal=0,
        ),
        _record(
            "final", 1, session_key="source-session", turn_ordinal=1,
            request_projection_id="final-projection",
        ),
    )

    candidates = tuple(WorkloadConstruction(WorkloadView.REQUEST).iter_construct(records))

    assert [candidate.candidate_id for candidate in candidates] == ["final-projection"]
    assert candidates[0].record_ids == ("final",)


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
                session_key="one-large-session",
                turn_ordinal=ordinal,
            )

    tracemalloc.start()
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=records(),
        journal=PreparationJournal(counts={"source_rows": 10_000}),
    )
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    construction = WorkloadConstruction(WorkloadView.SESSION)
    candidate = next(PreparedDatasetStore.open_candidates(prepared, construction))
    first_records = tuple(
        itertools.islice(
            PreparedDatasetStore.open_candidate_records(
                prepared, construction, candidate.candidate_id
            ),
            2,
        )
    )
    assert candidate.turn_count == 10_000
    assert [record.source_request_id for record in first_records] == ["turn-0", "turn-1"]
    assert peak_bytes < 20 * 1024 * 1024
