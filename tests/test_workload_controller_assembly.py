from __future__ import annotations

from support import workload_compilation_for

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


class _EmptyFeed:
    plan = FeedPlan()

    def fetch_units(self, _units, _bytes):
        return ()

    def exhausted(self):
        return True


def _workloads():
    return (
        FixedConcurrencyConfig(concurrency=2),
        RequestRateConfig(request_rate=10, max_in_flight_requests=3),
        HistoricalReplayConfig(time_scale=2, max_in_flight_requests=3),
        FixedActiveSessionsConfig(
            active_sessions=2,
            max_in_flight_requests=2,
            think_time={"kind": "zero"},
        ),
        SessionRequestRateConfig(
            request_rate=8,
            max_active_sessions=3,
            max_in_flight_requests=2,
            think_time={"kind": "zero"},
            session_admission={
                "kind": "weighted-ready-vs-new",
                "ready_weight": 1,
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
def test_workload_resolution_keeps_private_components_out_of_public_graph(workload) -> None:
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(workload), plugin_graph=_graph(workload)
    )
    graph = PluginGraph(resolution.bindings[:1])

    assert graph.plugin("workload").name == f"test/{workload.kind}"
    assert [item["slot"] for item in graph.manifest()] == ["workload"]
    assert resolution.workload == workload
    assert resolution.bindings[0].category == "workload"


def test_each_trial_gets_isolated_private_policy_instances_from_frozen_resolution() -> None:
    workload = _workloads()[-1]
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(workload), plugin_graph=_graph(workload)
    )

    first = resolve_trial_input(
        "run",
        "first",
        _EmptyFeed(),
        resolution,
        global_seed=2024,
        trial_identity="first",
    )
    second = resolve_trial_input(
        "run",
        "second",
        _EmptyFeed(),
        resolution,
        global_seed=2024,
        trial_identity="second",
    )

    assert first.policy is not second.policy
    assert first.policy.arrival_policy is not second.policy.arrival_policy
    assert first.policy.ready_selection is not second.policy.ready_selection
    assert first.policy.policy_hash != second.policy.policy_hash


def test_changed_workload_cannot_replace_frozen_resolution() -> None:
    frozen = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "fixed", "seconds": 1},
    )
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(frozen), plugin_graph=_graph(frozen)
    )

    trial = resolve_trial_input(
        "run",
        "trial",
        _EmptyFeed(),
        resolution,
        global_seed=2024,
        trial_identity="trial",
    )

    assert trial.policy.session_think_time_ns(None, None, None) == 1_000_000_000
