from __future__ import annotations

from dataclasses import replace

from perf_benchmark.core.models import ChatInput, Message, WorkloadView
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    PreparationJournal,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.selection import (
    SelectionDemand,
    SelectionEngine,
    SelectionPolicy,
    SelectionStore,
    materialize_selection,
)
from perf_benchmark.datasets.preparation.token_index import CandidateTokenIndexStore


REQUEST_CONSTRUCTION = WorkloadConstruction(WorkloadView.REQUEST)


def _record(index: int) -> CanonicalWorkloadRecord:
    return CanonicalWorkloadRecord(
        source_request_id=f"request-{index}",
        request_projection_id=f"request-{index}",
        model_input=ChatInput((Message("user", str(index)),)),
        input_kind=CanonicalInputKind.CHAT,
        source_order=index,
    )


def test_selection_shortage_fails_before_selected_materialization(tmp_path):
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=(_record(index) for index in range(3)),
        journal=PreparationJournal(counts={"source_rows": 3}),
    )

    try:
        SelectionEngine().select(
            PreparedDatasetStore.open_candidates(prepared, REQUEST_CONSTRUCTION),
            demand=SelectionDemand(measured_count=4),
            prepared=prepared,
        )
    except ValueError as error:
        assert "required=4" in str(error)
    else:
        raise AssertionError("selection shortage should fail")


def test_selection_rejects_an_unbounded_candidate_universe(tmp_path):
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared-unbounded",
        records=(_record(index) for index in range(3)),
        journal=PreparationJournal(counts={"source_rows": 3}),
    )

    try:
        SelectionEngine().select(
            PreparedDatasetStore.open_candidates(prepared, REQUEST_CONSTRUCTION),
            prepared=prepared,
        )
    except ValueError as error:
        assert "finite Trial demand" in str(error)
    else:
        raise AssertionError("unbounded Selection should fail before candidate collection")


def test_first_n_selection_materializes_only_selected_candidates(tmp_path):
    records = tuple(_record(index) for index in range(1_200))
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=records,
        journal=PreparationJournal(counts={"source_rows": len(records)}),
    )
    selection = SelectionEngine().select(
        PreparedDatasetStore.open_candidates(prepared, REQUEST_CONSTRUCTION),
        policy=SelectionPolicy(order_by=("source_order", "candidate_id")),
        demand=SelectionDemand(measured_count=1_000),
        prepared=prepared,
    )

    workload = materialize_selection(
        prepared, selection, construction=REQUEST_CONSTRUCTION
    )

    assert selection.candidate_ids == tuple(f"request-{index}" for index in range(1_000))
    assert [unit.unit_id for unit in workload.units] == list(selection.candidate_ids)
    assert workload.units[0].request.source_request_id == "request-0"


def test_policy_identity_and_hash_are_reproducible(tmp_path):
    records = tuple(_record(index) for index in range(5))
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=records,
        journal=PreparationJournal(counts={"source_rows": len(records)}),
    )
    engine = SelectionEngine()
    kwargs = {
        "policy": SelectionPolicy(order_by=("stable-random",), seed=7),
        "demand": SelectionDemand(measured_count=3),
        "prepared": prepared,
    }

    first = engine.select(
        PreparedDatasetStore.open_candidates(prepared, REQUEST_CONSTRUCTION), **kwargs
    )
    second = engine.select(
        PreparedDatasetStore.open_candidates(prepared, REQUEST_CONSTRUCTION), **kwargs
    )

    assert first.selection_id == second.selection_id
    assert first.selected_ids_hash == second.selected_ids_hash
    assert first.entries == second.entries

    reference = SelectionStore.publish(tmp_path / "selection.sqlite3", first)
    reopened = SelectionStore.open(reference)
    assert reopened.entries == first.entries
    assert reopened.selected_ids_hash == first.selected_ids_hash


def test_user_quota_preserves_global_order_with_disk_backed_state(tmp_path):
    records = tuple(
        replace(_record(index), user_key=user)
        for index, user in enumerate(("alice", "alice", "bob", "carol", "bob"))
    )
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared-quota",
        records=records,
        journal=PreparationJournal(counts={"source_rows": len(records)}),
    )

    selection = SelectionEngine().select(
        PreparedDatasetStore.open_candidates(prepared, REQUEST_CONSTRUCTION),
        policy=SelectionPolicy(user_quota=1),
        demand=SelectionDemand(measured_count=3),
        prepared=prepared,
    )

    assert selection.candidate_ids == ("request-0", "request-2", "request-3")


def test_session_selection_never_materializes_a_partial_conversation(tmp_path):
    records = tuple(
        replace(
            _record(index),
            source_request_id=request_id,
            conversation_key=conversation_id,
            session_key=conversation_id,
            turn_ordinal=turn_ordinal,
        )
        for index, request_id, conversation_id, turn_ordinal in (
            (0, "c1-turn-0", "c1", 0),
            (1, "c1-turn-1", "c1", 1),
            (2, "c2-turn-0", "c2", 0),
        )
    )
    construction = WorkloadConstruction(WorkloadView.SESSION)
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared-sessions",
        records=records,
        journal=PreparationJournal(counts={"source_rows": len(records)}),
    )

    selection = SelectionEngine().select(
        PreparedDatasetStore.open_candidates(prepared, construction),
        policy=SelectionPolicy(candidate_pool_cap=1),
        demand=SelectionDemand(measured_count=1),
        prepared=prepared,
    )
    workload = materialize_selection(prepared, selection, construction=construction)

    assert selection.candidate_ids == ("c1",)
    assert len(workload.units) == 1
    assert workload.units[0].unit_id == "c1"
    assert [turn.turn_id for turn in workload.units[0].turns] == [
        "c1-turn-0",
        "c1-turn-1",
    ]

    class Tokenizer:
        @staticmethod
        def encode(text, *, add_special_tokens):
            return text.split()

    try:
        CandidateTokenIndexStore.build_or_open(
            tmp_path / "session-token-index.sqlite3",
            prepared=prepared,
            construction=construction,
            tokenizer=Tokenizer(),
        )
    except ValueError as error:
        assert "independent-request candidates" in str(error)
    else:
        raise AssertionError("Session candidates must reject single-value token bounds")

    independent = WorkloadConstruction(WorkloadView.REQUEST)
    try:
        independent.materialize(
            workload.candidates, {record.source_request_id: record for record in records}
        )
    except ValueError as error:
        assert "frozen Workload View contract" in str(error)
    else:
        raise AssertionError("Session candidates must not use independent construction")


def test_token_index_is_built_only_for_token_dependent_policy(tmp_path):
    class Tokenizer:
        def __init__(self):
            self.calls = 0
            self.resource_identity = "tokenizer-a"
            self.version = "counter-v1"

        def encode(self, text, *, add_special_tokens):
            assert add_special_tokens is False
            self.calls += 1
            return text.split()

        def count(self, text):
            return len(self.encode(text, add_special_tokens=False))

    records = tuple(
        replace(
            _record(index),
            model_input=ChatInput((Message("user", "x " * (index + 1)),)),
        )
        for index in range(5)
    )
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared-token-policy",
        records=records,
        journal=PreparationJournal(counts={"source_rows": len(records)}),
    )
    tokenizer = Tokenizer()
    ordinary = SelectionEngine().select(
        PreparedDatasetStore.open_candidates(prepared, REQUEST_CONSTRUCTION),
        demand=SelectionDemand(measured_count=2),
        prepared=prepared,
    )
    assert tokenizer.calls == 0
    materialize_selection(
        prepared, ordinary, construction=REQUEST_CONSTRUCTION, tokenizer=tokenizer
    )
    assert tokenizer.calls == 2

    token_index = CandidateTokenIndexStore.build_or_open(
        tmp_path / "token-index.sqlite3",
        prepared=prepared,
        construction=REQUEST_CONSTRUCTION,
        tokenizer=tokenizer,
    )
    assert tokenizer.calls == 7
    selected = SelectionEngine().select(
        PreparedDatasetStore.open_candidates(prepared, REQUEST_CONSTRUCTION),
        policy=SelectionPolicy(minimum_input_tokens=3, maximum_input_tokens=4),
        demand=SelectionDemand(measured_count=2),
        prepared=prepared,
        token_index=token_index,
    )
    assert selected.candidate_ids == ("request-2", "request-3")

    reused = CandidateTokenIndexStore.build_or_open(
        tmp_path / "token-index.sqlite3",
        prepared=prepared,
        construction=REQUEST_CONSTRUCTION,
        tokenizer=tokenizer,
    )
    assert reused.identity == token_index.identity
    assert tokenizer.calls == 7

    tokenizer.resource_identity = "tokenizer-b"
    rebuilt = CandidateTokenIndexStore.build_or_open(
        tmp_path / "token-index.sqlite3",
        prepared=prepared,
        construction=REQUEST_CONSTRUCTION,
        tokenizer=tokenizer,
    )
    assert rebuilt.identity != token_index.identity
    assert tokenizer.calls == 12
