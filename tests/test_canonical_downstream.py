from __future__ import annotations

from datetime import datetime, timezone

import pytest

from perf_benchmark.core.models import ChatInput, CompletionInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
)
from perf_benchmark.datasets.preparation.construction import (
    ConversationKeyPartition,
    WorkloadConstruction,
    WorkloadConstructor,
    WorkloadUnitKind,
)
from perf_benchmark.datasets.preparation.downstream import (
    SelectionDemand,
    select_candidates,
    materialize_workload,
)
from perf_benchmark.application.canonical_workload import materialize_canonical_workload
from perf_benchmark.application.canonical_protocol import ProtocolCompatibilityError


def _record(request_id: str, order: int, *, conversation=None, ordinal=None):
    return CanonicalWorkloadRecord(
        source_request_id=request_id,
        model_input=(
            ChatInput((Message("user", request_id),))
            if conversation is not None
            else CompletionInput(request_id)
        ),
        input_kind=(CanonicalInputKind.CHAT if conversation is not None else CanonicalInputKind.COMPLETION),
        source_order=order,
        conversation_key=conversation,
        turn_ordinal=ordinal,
        historical_usage=HistoricalTokenUsage(prompt_tokens=3, completion_tokens=2),
        source_created_at=datetime(2026, 8, 7, tzinfo=timezone.utc),
        requested_output_limit=4,
    )


def test_selector_consumes_complete_candidates_and_materializer_uses_canonical_facts():
    records = (_record("one", 0), _record("two", 1))
    candidates = tuple(
        WorkloadConstructor().iter_construct(records, unit_kind=WorkloadUnitKind.INDEPENDENT)
    )

    selected = select_candidates(candidates, SelectionDemand(limit=1))
    workload = materialize_workload(
        selected,
        {record.source_request_id: record for record in records},
        construction=WorkloadConstruction(WorkloadUnitKind.INDEPENDENT),
    )

    assert [unit.unit_id for unit in workload.units] == ["one"]
    assert workload.units[0].request.max_output_tokens == 4
    assert workload.units[0].request.expected_input_tokens == 3


def test_session_materialization_preserves_canonical_turn_order():
    records = (_record("one", 0, conversation="c", ordinal=0), _record("two", 1, conversation="c", ordinal=1))
    candidates = tuple(
        WorkloadConstructor().iter_construct(
            records,
            unit_kind=WorkloadUnitKind.SESSION,
            partition=ConversationKeyPartition(),
        )
    )

    workload = materialize_canonical_workload(
        candidates,
        {record.source_request_id: record for record in records},
        construction=WorkloadConstruction(
            WorkloadUnitKind.SESSION,
            ConversationKeyPartition(),
        ),
        protocol="openai-chat",
    )

    assert workload.units[0].unit_id == "c"
    assert [turn.turn_id for turn in workload.units[0].turns] == ["one", "two"]


def test_static_protocol_mismatch_is_rejected_before_materialization():
    records = (_record("one", 0),)
    candidates = tuple(
        WorkloadConstructor().iter_construct(records, unit_kind=WorkloadUnitKind.INDEPENDENT)
    )

    with pytest.raises(ProtocolCompatibilityError, match="canonical input kind"):
        materialize_canonical_workload(
            candidates,
            {"one": records[0]},
            construction=WorkloadConstruction(WorkloadUnitKind.INDEPENDENT),
            protocol="openai-chat",
        )
