from __future__ import annotations

from support import workload_compilation_for

from dataclasses import FrozenInstanceError

import pytest

from perf_benchmark.plugins.host.catalog import PluginActivation
from perf_benchmark.application.composition.assembly import PluginGraph
from perf_benchmark.engine.resolution.workload import CONTROLLERS
from perf_benchmark.application.composition.scheduling_plan import (
    resolve_scheduling_resolution,
    resolve_trial_input,
)
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.scheduling.specs import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)


class _Feed:
    plan = FeedPlan()

    def fetch_units(self, _units, _bytes):
        return ()

    def exhausted(self):
        return True


def _workloads():
    return (
        FixedConcurrencyConfig(concurrency=3, duration_s=2),
        RequestRateConfig(request_rate=10, max_in_flight_requests=4, duration_s=2),
        HistoricalReplayConfig(time_scale=2, max_in_flight_requests=5),
        FixedActiveSessionsConfig(
            active_sessions=3,
            max_in_flight_requests=2,
            think_time={"kind": "fixed", "seconds": 1},
        ),
        SessionRequestRateConfig(
            request_rate=8,
            max_active_sessions=3,
            max_in_flight_requests=2,
            think_time={"kind": "zero"},
            session_admission={
                "kind": "weighted-ready-vs-new",
                "ready_weight": 3,
                "new_session_weight": 1,
            },
        ),
    )


def _graph(workload):
    return PluginGraph(
        (
            PluginActivation(
                name=f"test/{workload.kind}",
                plugin=f"test/{workload.kind}",
                version="1",
                scope="execution",
                config=workload.model_dump(mode="json"),
                criticality="required",
                provides=("workload",),
                factory=CONTROLLERS[workload.kind],
            ),
        )
    )


@pytest.mark.parametrize("workload", _workloads(), ids=lambda item: item.kind)
def test_trial_input_is_built_from_one_frozen_workload_resolution(workload) -> None:
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(workload), plugin_graph=_graph(workload)
    )
    trial = resolve_trial_input(
        "run",
        "trial",
        _Feed(),
        resolution,
        global_seed=2024,
        trial_identity="trial",
    )

    assert trial.policy.manifest()["bindings"][0]["provides"] == ["workload"]
    assert trial.policy.manifest()["scheduling_policy_hash"] == trial.policy.policy_hash
    assert trial.limits.max_in_flight > 0


def test_private_component_manifest_is_not_a_public_graph_manifest() -> None:
    workload = _workloads()[-1]
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(workload), plugin_graph=_graph(workload)
    )
    graph = PluginGraph((resolution.bindings[0],))

    assert [item["slot"] for item in graph.manifest()] == ["workload"]
    assert resolution.workload_kind == workload.kind


def test_resolution_is_immutable_and_trial_instances_are_isolated() -> None:
    workload = _workloads()[-1]
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(workload), plugin_graph=_graph(workload)
    )
    first = resolve_trial_input(
        "run",
        "one",
        _Feed(),
        resolution,
        global_seed=2024,
        trial_identity="one",
    )
    second = resolve_trial_input(
        "run",
        "two",
        _Feed(),
        resolution,
        global_seed=2024,
        trial_identity="two",
    )

    assert first.policy is not second.policy
    assert first.policy.arrival_policy is not second.policy.arrival_policy
    assert first.policy.policy_hash != second.policy.policy_hash
    with pytest.raises(FrozenInstanceError):
        resolution.workload_kind = "changed"


def test_runtime_uses_the_resolution_workload_instead_of_changed_input() -> None:
    frozen = _workloads()[3]
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(frozen), plugin_graph=_graph(frozen)
    )
    trial = resolve_trial_input(
        "run",
        "trial",
        _Feed(),
        resolution,
        global_seed=2024,
        trial_identity="trial",
    )

    assert trial.policy.session_think_time_ns(None, None, None) == 1_000_000_000
