from __future__ import annotations

from support import workload_compilation_for

from types import SimpleNamespace

from perf_benchmark.application.composition.scheduling_plan import (
    resolve_scheduling_resolution,
    resolve_trial_input,
)
from perf_benchmark.plugins.host.catalog import PluginActivation
from perf_benchmark.application.composition.assembly import PluginGraph
from perf_benchmark.engine.resolution.workload import CONTROLLERS
from perf_benchmark.application.execution.phase_execution import _scheduling_trial_identity
from perf_benchmark.core.models import ArrivalKind, FeedPlan, ReadyDispatch
from perf_benchmark.engine.policies.arrival import RequestRateArrival
from perf_benchmark.engine.policies.session import DistributionThinkTime, WeightedReadyVsNewAdmission
from perf_benchmark.engine.kernel.trial import ReadySelectionPolicy
from perf_benchmark.scheduling.specs import (
    DistributionThinkTimeConfig,
    RequestRateConfig,
)
from perf_benchmark.core.randomness import SchedulingRandomness


class _EmptyFeed:
    plan = FeedPlan()

    async def fetch_units_async(self, _units, _bytes):
        return ()

    def exhausted(self):
        return True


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


def _trial(workload, *, trial_id: str, global_seed: int):
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(workload), plugin_graph=_graph(workload)
    )
    return resolve_trial_input(
        "run",
        trial_id,
        _EmptyFeed(),
        resolution,
        global_seed=global_seed,
        trial_identity=trial_id,
    )


def test_stochastic_arrivals_are_trial_isolated_and_repeated_trials_match() -> None:
    workload = RequestRateConfig(
        request_rate=10,
        arrival=ArrivalKind.POISSON,
        max_in_flight_requests=2,
    )

    first = _trial(workload, trial_id="trial-a", global_seed=17)
    repeated = _trial(workload, trial_id="trial-a", global_seed=17)
    distinct = _trial(workload, trial_id="trial-b", global_seed=17)

    first_offsets = [first.policy.next_arrival_ns() for _ in range(8)]
    assert first_offsets == [repeated.policy.next_arrival_ns() for _ in range(8)]
    assert [distinct.policy.next_arrival_ns() for _ in range(8)] != first_offsets


def test_stable_policy_events_do_not_depend_on_ready_order() -> None:
    randomness = SchedulingRandomness(global_seed=17, trial_identity="trial")
    first = ReadySelectionPolicy(ReadyDispatch.RANDOM, randomness=randomness)
    second = ReadySelectionPolicy(ReadyDispatch.RANDOM, randomness=randomness)
    ready = (
        SimpleNamespace(candidate_id="candidate-a", session_order=0),
        SimpleNamespace(candidate_id="candidate-b", session_order=1),
        SimpleNamespace(candidate_id="candidate-c", session_order=2),
    )

    assert [first.choose(ready).candidate_id for _ in range(12)] == [
        second.choose(tuple(reversed(ready))).candidate_id for _ in range(12)
    ]
    assert len({first.choose(ready).candidate_id for _ in range(12)}) > 1


def test_scheduling_randomness_accepts_unicode_stable_ids() -> None:
    first = SchedulingRandomness(17, "trial-测试").rng("ready", "请求-A").random()
    second = SchedulingRandomness(17, "trial-测试").rng("ready", "请求-A").random()

    assert first == second


def test_semantic_trial_identity_excludes_run_storage_id() -> None:
    workload = RequestRateConfig(request_rate=10, max_in_flight_requests=2)
    first = SimpleNamespace(
        point_id="run-a-point-0001",
        repetition_index=1,
        workload=workload,
        input_condition="none",
        output_tokens=None,
    )
    second = SimpleNamespace(
        point_id="run-b-point-0001",
        repetition_index=1,
        workload=workload,
        input_condition="none",
        output_tokens=None,
    )

    assert _scheduling_trial_identity(first) == _scheduling_trial_identity(second)


def test_random_policy_components_use_distinct_domain_streams() -> None:
    randomness = SchedulingRandomness(global_seed=17, trial_identity="trial")
    first_arrival = RequestRateArrival(10, ArrivalKind.POISSON, randomness=randomness)
    second_arrival = RequestRateArrival(10, ArrivalKind.POISSON, randomness=randomness)
    think_time_config = DistributionThinkTimeConfig.model_validate(
        {
            "kind": "distribution",
            "distribution": "exponential",
            "mean": "1s",
            "min": "100ms",
            "max": "5s",
        }
    )
    first_think = DistributionThinkTime(think_time_config, randomness=randomness)
    second_think = DistributionThinkTime(think_time_config, randomness=randomness)
    first_admission = WeightedReadyVsNewAdmission(1, 1, randomness=randomness)
    second_admission = WeightedReadyVsNewAdmission(1, 1, randomness=randomness)
    repeated_admission = WeightedReadyVsNewAdmission(1, 1, randomness=randomness)
    current = SimpleNamespace(turn_id="turn-0")
    next_turn = SimpleNamespace(turn_id="turn-1")
    snapshot = SimpleNamespace(
        ready_count=1,
        can_admit=True,
        pending_session=SimpleNamespace(unit_id="session-a"),
        active_count=1,
    )

    first_offsets = [first_arrival.next_due_ns() for _ in range(8)]
    interleaved_offsets = []
    for _ in range(8):
        second_think.delay_ns(current, next_turn, SimpleNamespace())
        second_admission.choose(snapshot)
        interleaved_offsets.append(second_arrival.next_due_ns())

    assert first_offsets == interleaved_offsets
    assert first_think.delay_ns(current, next_turn, SimpleNamespace()) == second_think.delay_ns(
        current, next_turn, SimpleNamespace()
    )
    assert [first_admission.choose(snapshot) for _ in range(12)] == [
        repeated_admission.choose(snapshot) for _ in range(12)
    ]
