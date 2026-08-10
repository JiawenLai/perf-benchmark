from __future__ import annotations

from perf_benchmark.results.facts import (
    RunArtifactFacts,
    RunArtifactKind,
    RunFacts,
    TrialAllocationFacts,
    TrialFacts,
)


def run_facts(*, route: dict[str, object] | None = None) -> RunFacts:
    return RunFacts(
        preparation_execution_id="preparation-1",
        prepared_dataset_identity="dataset-1",
        route_facts=route or {},
        component_graph_hash="component-graph-1",
        diagnostics={},
        artifacts=(
            RunArtifactFacts(RunArtifactKind.PREPARED_DATASET, "dataset-1"),
        ),
    )


def trial_facts(
    *,
    selection_id: str = "selection-1",
    allocation_hash: str = "allocation-1",
) -> TrialFacts:
    return TrialFacts(
        selection_id=selection_id,
        prepared_dataset_identity="dataset-1",
        selection_artifact_identity=f"{selection_id}-artifact",
        prepared_workload_identity=f"{selection_id}-workload",
        selected_ids_hash=f"{selection_id}-ids",
        selection_policy_identity="selection-policy-v1",
        selection_diagnostics=(),
        input_condition={},
        output_tokens=None,
        eligible_count=1,
        required_units=1,
        allocation=TrialAllocationFacts(
            allocation_hash=allocation_hash,
            warmup_rank_start=0,
            warmup_rank_count=0,
            warmup_ids_hash=None,
            measured_rank_start=0,
            measured_rank_count=1,
            measured_ids_hash=f"{selection_id}-ids",
        ),
    )
