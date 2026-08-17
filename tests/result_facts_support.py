from __future__ import annotations

from perf_benchmark.results.facts import (
    RunArtifactFacts,
    RunArtifactKind,
    RunFacts,
    TrialAllocationFacts,
    TrialFacts,
)

STEADY_POLICY = {
    "kind": "occupancy_v1",
    "min_occupancy_ratio": 0.9,
    "min_duration_s": 1.0,
}


def run_facts(*, route: dict[str, object] | None = None) -> RunFacts:
    return RunFacts(
        prepared_dataset_identity="dataset-1",
        route_facts=route or {},
        component_graph_hash="component-graph-1",
        diagnostics={},
        population={"source_rows": 1, "accepted_canonical_records": 1},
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
        workload_view="request",
        context_mode="recorded-snapshot",
        turn_shape="recorded-snapshot",
        selection_policy={"kind": "uniform"},
        selection_demand={"required_count": 1, "warmup_count": 0, "measured_count": 1},
        candidate_token_index_identity="token-index-1",
        population={
            "source_rows": 1,
            "request_projection_candidates": 1,
            "source_session_population": 1,
            "executable_session_population": 0,
            "eligible_sequences": 1,
            "selected_sequences": 1,
            "trial_session_supply": 0,
        },
    )
