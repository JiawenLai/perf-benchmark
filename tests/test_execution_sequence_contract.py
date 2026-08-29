from __future__ import annotations

from perf_benchmark.core.models import ChatInput, ExecutionSequence, Message
from perf_benchmark.corpus import InputKind, Sample
from perf_benchmark.datasets.preparation.construction import (
    WorkloadConstruction,
    WorkloadView,
)


def _record(
    source_request_id: str,
    source_order: int,
    *,
    request_projection_id: str | None,
    session_key: str | None,
    turn_ordinal: int | None,
) -> Sample:
    return Sample(
        source_request_id=source_request_id,
        model_input=ChatInput((Message("user", source_request_id),)),
        input_kind=InputKind.CHAT,
        source_order=source_order,
        request_projection_id=request_projection_id,
        session_key=session_key,
        turn_ordinal=turn_ordinal,
    )


def test_request_view_consumes_only_explicit_request_projection_candidates() -> None:
    records = (
        _record(
            "conversation-1:0",
            0,
            request_projection_id=None,
            session_key="conversation-1",
            turn_ordinal=0,
        ),
        _record(
            "conversation-1:1",
            1,
            request_projection_id="conversation-1",
            session_key="conversation-1",
            turn_ordinal=1,
        ),
    )
    construction = WorkloadConstruction(WorkloadView.REQUEST)

    candidates = tuple(construction.iter_construct(records))
    workload = construction.materialize(
        candidates,
        {record.source_request_id: record for record in records},
    )

    assert [candidate.candidate_id for candidate in candidates] == ["conversation-1"]
    assert workload.units == (
        ExecutionSequence(
            sequence_id="conversation-1",
            workload_view=WorkloadView.REQUEST,
            turns=(workload.units[0].turns[0],),
            request_projection_id="conversation-1",
        ),
    )
    assert workload.units[0].turns[0].request.source_request_id == "conversation-1:1"


def test_session_view_consumes_only_explicit_membership_and_contiguous_turn_order() -> None:
    records = (
        _record("s:0", 10, request_projection_id="request-s", session_key="s", turn_ordinal=0),
        _record("s:1", 11, request_projection_id=None, session_key="s", turn_ordinal=1),
    )

    candidates = tuple(WorkloadConstruction(WorkloadView.SESSION).iter_construct(records))
    workload = WorkloadConstruction(WorkloadView.SESSION).materialize(
        candidates,
        {record.source_request_id: record for record in records},
    )

    assert [candidate.candidate_id for candidate in candidates] == ["s"]
    sequence = workload.units[0]
    assert isinstance(sequence, ExecutionSequence)
    assert sequence.workload_view is WorkloadView.SESSION
    assert sequence.session_key == "s"
    assert sequence.request_projection_id is None
    assert [turn.ordinal for turn in sequence.turns] == [0, 1]


def test_session_view_rejects_missing_explicit_membership() -> None:
    records = (_record("s:0", 0, request_projection_id=None, session_key=None, turn_ordinal=0),)

    try:
        tuple(WorkloadConstruction(WorkloadView.SESSION).iter_construct(records))
    except ValueError as error:
        assert "explicit Session Membership" in str(error)
    else:
        raise AssertionError("Session View accepted a record without explicit membership")


def test_one_turn_and_multi_turn_sequences_share_the_same_next_turn_lifecycle() -> None:
    request = (
        WorkloadConstruction(WorkloadView.REQUEST)
        .materialize(
            tuple(
                WorkloadConstruction(WorkloadView.REQUEST).iter_construct(
                    (
                        _record(
                            "r", 0, request_projection_id="r", session_key=None, turn_ordinal=None
                        ),
                    )
                )
            ),
            {"r": _record("r", 0, request_projection_id="r", session_key=None, turn_ordinal=None)},
        )
        .units[0]
    )
    session_records = (
        _record("s:0", 0, request_projection_id=None, session_key="s", turn_ordinal=0),
        _record("s:1", 1, request_projection_id=None, session_key="s", turn_ordinal=1),
    )
    session = (
        WorkloadConstruction(WorkloadView.SESSION)
        .materialize(
            tuple(WorkloadConstruction(WorkloadView.SESSION).iter_construct(session_records)),
            {record.source_request_id: record for record in session_records},
        )
        .units[0]
    )

    assert request.next_turn(0).request.source_request_id == "r"
    assert session.next_turn(0).request.source_request_id == "s:0"
    assert session.next_turn(1).request.source_request_id == "s:1"
