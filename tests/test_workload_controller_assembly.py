from __future__ import annotations

from dataclasses import replace

import pytest

from perf_benchmark.application.components import ComponentGraph
from perf_benchmark.application.scheduling import (
    resolve_scheduling_resolution,
    resolve_trial_input as _resolve_trial_input,
)
from perf_benchmark.scheduling.models import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import FeedPlan


class _EmptyFeed:
    plan = FeedPlan()

    async def fetch_units_async(self, _units, _bytes):
        return ()

    def exhausted(self):
        return True


def workload_plugin_bindings(workload):
    return resolve_scheduling_resolution(workload).bindings


def resolve_trial_input(run_id, trial_id, feed, workload, component_graph):
    return _resolve_trial_input(
        run_id,
        trial_id,
        feed,
        workload,
        component_graph,
        resolve_scheduling_resolution(workload),
        global_seed=2024,
        trial_identity=trial_id,
    )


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
            think_time={
                "kind": "distribution",
                "distribution": "exponential",
                "mean": "1s",
                "min": "100ms",
                "max": "5s",
            },
            session_admission={
                "kind": "weighted-ready-vs-new",
                "ready_weight": 1,
                "new_session_weight": 1,
            },
            ready_selection="random",
        ),
    )


@pytest.mark.parametrize("workload", _workloads(), ids=lambda item: item.kind)
def test_every_workload_resolves_one_binding_for_each_internal_policy_slot(workload) -> None:
    bindings = workload_plugin_bindings(workload)

    assert [binding.category for binding in bindings] == [
        "workload-controller",
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
    ]
    assert all(binding.order == index for index, binding in enumerate(bindings))
    assert all(binding.config is not None for binding in bindings)


def test_each_execution_builds_isolated_policy_and_rng_instances_from_frozen_bindings() -> None:
    workload = _workloads()[-1]
    graph = ComponentGraph(workload_plugin_bindings(workload))

    first = resolve_trial_input("run", "first", _EmptyFeed(), workload, graph)
    second = resolve_trial_input("run", "second", _EmptyFeed(), workload, graph)

    assert first.policy.policy_hash != second.policy.policy_hash
    assert first.policy is not second.policy
    assert first.policy.admission is not second.policy.admission
    assert first.policy.ready_selection is not second.policy.ready_selection
    assert first.policy.think_time is not second.policy.think_time
    assert first.policy.arrival_policy is not second.policy.arrival_policy
    assert first.policy.context_policy is not second.policy.context_policy
    assert first.policy.error is not second.policy.error


def test_runtime_arrival_ready_and_error_policies_are_created_by_frozen_bindings() -> None:
    workload = _workloads()[-1]
    bindings = list(workload_plugin_bindings(workload))

    class Arrival:
        def next_due_ns(self):
            return 17

    class Ready:
        def choose(self, ready):
            return ready[-1]

        def offer_continuity(self, _candidate):
            pass

        def offer_preference(self, _candidate):
            pass

        def commit(self, _candidate):
            pass

    class Error:
        def on_error(self, _failures):
            return "end-session"

    replacements = {
        "arrival-policy": lambda _value: Arrival(),
        "ready-selection-policy": lambda _value: Ready(),
        "error-policy": lambda _value: Error(),
    }
    bindings = [
        replace(binding, factory=replacements[binding.category])
        if binding.category in replacements
        else binding
        for binding in bindings
    ]

    trial = resolve_trial_input(
        "run", "trial", _EmptyFeed(), workload, ComponentGraph(tuple(bindings))
    )

    assert isinstance(trial.policy.arrival_policy, Arrival)
    assert isinstance(trial.policy.ready_selection, Ready)
    assert isinstance(trial.policy.error, Error)


def test_workload_bindings_are_deeply_frozen_and_manifest_complete() -> None:
    workload = _workloads()[-1]
    graph = ComponentGraph(workload_plugin_bindings(workload))

    manifest = graph.manifest()

    assert [item["slot"] for item in manifest] == [
        "workload-controller",
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
    ]
    with pytest.raises(TypeError):
        graph.bindings[0].config["kind"] = "changed"
