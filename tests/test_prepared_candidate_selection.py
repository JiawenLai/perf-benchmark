from __future__ import annotations

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    PreparationJournal,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction, WorkloadUnitKind
from perf_benchmark.datasets.preparation.selection import (
    SelectionDemand,
    SelectionEngine,
    SelectionPolicy,
    SelectionStore,
    materialize_selection,
)


def _record(index: int) -> CanonicalWorkloadRecord:
    return CanonicalWorkloadRecord(
        source_request_id=f"request-{index}",
        model_input=ChatInput((Message("user", str(index)),)),
        input_kind=CanonicalInputKind.CHAT,
        source_order=index,
    )


def test_selection_shortage_fails_before_selected_materialization(tmp_path):
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=(_record(index) for index in range(3)),
        journal=PreparationJournal(counts={"canonical": 3}),
        construction=WorkloadConstruction(WorkloadUnitKind.INDEPENDENT),
    )

    try:
        SelectionEngine().select(
            PreparedDatasetStore.open_candidates(prepared),
            demand=SelectionDemand(measured_count=4),
            prepared=prepared,
        )
    except ValueError as error:
        assert "required=4" in str(error)
    else:
        raise AssertionError("selection shortage should fail")


def test_first_n_selection_materializes_only_selected_candidates(tmp_path):
    records = tuple(_record(index) for index in range(1_200))
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=records,
        journal=PreparationJournal(counts={"canonical": len(records)}),
        construction=WorkloadConstruction(WorkloadUnitKind.INDEPENDENT),
    )
    selection = SelectionEngine().select(
        PreparedDatasetStore.open_candidates(prepared),
        policy=SelectionPolicy(order_by=("source_order", "candidate_id")),
        demand=SelectionDemand(measured_count=1_000),
        prepared=prepared,
    )

    workload = materialize_selection(prepared, selection)

    assert selection.candidate_ids == tuple(f"request-{index}" for index in range(1_000))
    assert [unit.unit_id for unit in workload.units] == list(selection.candidate_ids)
    assert workload.units[0].request.source_request_id == "request-0"


def test_policy_identity_and_hash_are_reproducible(tmp_path):
    records = tuple(_record(index) for index in range(5))
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=records,
        journal=PreparationJournal(counts={"canonical": len(records)}),
        construction=WorkloadConstruction(WorkloadUnitKind.INDEPENDENT),
    )
    engine = SelectionEngine()
    kwargs = {
        "policy": SelectionPolicy(order_by=("stable-random",), seed=7),
        "demand": SelectionDemand(measured_count=3),
        "prepared": prepared,
    }

    first = engine.select(PreparedDatasetStore.open_candidates(prepared), **kwargs)
    second = engine.select(PreparedDatasetStore.open_candidates(prepared), **kwargs)

    assert first.selection_id == second.selection_id
    assert first.selected_ids_hash == second.selected_ids_hash
    assert first.entries == second.entries

    reference = SelectionStore.publish(tmp_path / "selection.sqlite3", first)
    reopened = SelectionStore.open(reference)
    assert reopened.entries == first.entries
    assert reopened.selected_ids_hash == first.selected_ids_hash
