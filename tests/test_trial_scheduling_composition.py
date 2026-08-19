from __future__ import annotations

from result_facts_support import STEADY_POLICY, run_facts, trial_facts

import asyncio
import json
import sqlite3
from dataclasses import FrozenInstanceError, fields, replace

import pytest
from perf_benchmark.application.components import ComponentGraph
from perf_benchmark.application.controllers import (
    ADMISSION_POLICIES,
    CONTEXT_POLICIES,
    CONTROLLERS,
    THINK_TIME_POLICIES,
)
from perf_benchmark.application.scheduling import (
    resolve_scheduling_resolution,
    resolve_trial_input as _resolve_trial_input,
)
from perf_benchmark.scheduling.models import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FixedThinkTimeConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import (
    ArrivalKind,
    ExhaustionPolicy,
    FeedPlan,
    ReadyDispatch,
    SessionErrorAction,
)
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.engine.admission import AlwaysAdmit
from perf_benchmark.engine.admission import RejectRequestDecision
from perf_benchmark.engine.session import RecordedContextPolicy
from perf_benchmark.engine.trial import (
    AbortTrial,
    ActivateSession,
    AdmitRequest,
    AdvanceSession,
    ArrivalMode,
    AttemptCompletionRef,
    CapacityArrival,
    CandidateRef,
    CandidateKind,
    CompleteRequest,
    DeferRequest,
    DispatchTurn,
    EndSession,
    HistoricalArrival,
    ReadySelectionPolicy,
    RejectRequest,
    ResolvedSchedulingPolicy,
    RetryTurn,
    NotApplicablePolicy,
    SchedulingReason,
    SchedulingSnapshot,
    SnapshotCause,
    TrialInput,
    TrialLimits,
)
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.facts import SchedulingFacts, SchedulingExecution
from perf_benchmark.results.ingestion import PersistedFactIngestion


class RecordingFeed:
    def __init__(self, plan: FeedPlan = FeedPlan()) -> None:
        self.plan = plan
        self.calls: list[tuple[int, int]] = []

    def fetch_units(self, max_units: int, max_bytes: int):
        self.calls.append((max_units, max_bytes))
        return ()

    def exhausted(self) -> bool:
        return True


class AsyncRecordingFeed(RecordingFeed):
    async def fetch_units_async(self, max_units: int, max_bytes: int):
        await asyncio.sleep(0)
        self.calls.append((max_units, max_bytes))
        return ()


def workload_plugin_bindings(workload):
    return resolve_scheduling_resolution(workload).bindings


def resolve_trial_input(
    run_id, trial_id, feed, workload, component_graph, resolution=None, *, global_seed=2024,
    trial_identity=None,
):
    return _resolve_trial_input(
        run_id,
        trial_id,
        feed,
        workload,
        component_graph,
        resolution or resolve_scheduling_resolution(workload),
        global_seed=global_seed,
        trial_identity=trial_id if trial_identity is None else trial_identity,
    )


def test_trial_contract_is_immutable_bounded_and_body_free() -> None:
    feed = AsyncRecordingFeed()
    candidate = CandidateRef("unit-1", generation=3)
    completion = AttemptCompletionRef(
        "attempt-1", generation=4, candidate=candidate, succeeded=False
    )
    snapshot = SchedulingSnapshot(
        cause=SnapshotCause.ATTEMPT_COMPLETION,
        now_ns=10,
        in_flight=1,
        active_sessions=0,
        candidate=candidate,
        completion=completion,
    )
    limits = TrialLimits(
        max_in_flight=2,
        max_active_sessions=0,
        max_buffered_units=2,
        max_buffered_bytes=1024,
        max_context_bytes=0,
    )
    marker = NotApplicablePolicy("test")
    policy = ResolvedSchedulingPolicy(
        (PluginBinding("controller", "test", "1"),),
        CapacityArrival(1),
        AlwaysAdmit(),
        marker,
        marker,
        marker,
        marker,
    )
    trial = TrialInput("run-1", "trial-1", feed, policy, None, 5_000, limits)

    assert trial.feed is feed
    assert snapshot.candidate == candidate
    assert trial.limits.max_buffered_bytes == 1024
    with pytest.raises(FrozenInstanceError):
        trial.trial_id = "changed"

    commands = (
        ActivateSession(candidate),
        AdmitRequest(candidate),
        DeferRequest(candidate, 20, "capacity-guard"),
        RejectRequest(candidate, "policy-rejected"),
        DispatchTurn(candidate),
        CompleteRequest(completion),
        RetryTurn(completion),
        AdvanceSession(completion),
        EndSession(completion, SchedulingReason.SESSION_ERROR_POLICY),
        AbortTrial(completion, SchedulingReason.SESSION_ERROR_POLICY),
    )
    forbidden = {"prompt", "response", "payload", "callback", "task", "feed"}
    for value in (candidate, completion, snapshot, *commands):
        assert forbidden.isdisjoint(field.name for field in fields(value))

    with pytest.raises(ValueError, match="admission reason"):
        RejectRequest(candidate, "prompt=TOP-SECRET")
    for command_type, arguments in (
        (EndSession, (completion, "response=TOP-SECRET")),
        (AbortTrial, (completion, "payload=TOP-SECRET")),
    ):
        with pytest.raises(TypeError, match="SchedulingReason"):
            command_type(*arguments)
    with pytest.raises(ValueError, match="due_ns"):
        DeferRequest(candidate, -1, "capacity-guard")
def _workloads():
    return (
        FixedConcurrencyConfig(concurrency=3, duration_s=2),
        RequestRateConfig(
            request_rate=10,
            arrival=ArrivalKind.POISSON,
            max_in_flight_requests=4,
            duration_s=2,
        ),
        HistoricalReplayConfig(time_scale=2, max_in_flight_requests=5),
        FixedActiveSessionsConfig(
            active_sessions=3,
            max_in_flight_requests=2,
            think_time={"kind": "fixed", "seconds": 1},
            context={"kind": "append-actual-output", "max_mb": 2},
        ),
        SessionRequestRateConfig(
            request_rate=8,
            max_active_sessions=6,
            max_in_flight_requests=3,
            think_time={"kind": "zero"},
            context={"kind": "recorded"},
            session_admission={
                "kind": "weighted-ready-vs-new",
                "ready_weight": 3,
                "new_session_weight": 1,
            },
        ),
    )


def _resolved(workload):
    return resolve_trial_input(
        "run",
        workload.kind,
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )


@pytest.mark.parametrize("workload", _workloads(), ids=lambda value: value.kind)
def test_all_workload_modes_resolve_to_one_frozen_trial_input(workload) -> None:
    graph = ComponentGraph(workload_plugin_bindings(workload))

    resolved = resolve_trial_input(
        run_id="run-1",
        trial_id="trial-1",
        feed=RecordingFeed(FeedPlan(max_units=7, max_bytes=3 * 1024 * 1024)),
        workload=workload,
        component_graph=graph,
    )

    assert resolved.run_id == "run-1"
    assert resolved.limits.max_buffered_units == 7
    assert resolved.limits.max_buffered_bytes == 3 * 1024 * 1024
    assert resolved.limits.max_context_bytes == (
        2 * 1024 * 1024 if workload.kind == "fixed-active-sessions" else 0
    )
    assert resolved.drain_timeout_ns == int(workload.drain_timeout_s * 1e9)
    assert len(resolved.policy.policy_hash) == 64
    assert resolved.policy.admission is not None
    assert resolved.policy.ready_selection is not None
    assert resolved.policy.think_time is not None
    assert resolved.policy.error is not None

    is_session = workload.kind in {"fixed-active-sessions", "session-request-rate"}
    candidate = CandidateRef(
        "unit-1",
        generation=0,
        kind=CandidateKind.SESSION if is_session else CandidateKind.INDEPENDENT,
    )
    snapshot = SchedulingSnapshot(
        cause=(
            SnapshotCause.SESSION_SELECTION
            if is_session
            else SnapshotCause.INDEPENDENT_ADMISSION
        ),
        now_ns=0,
        in_flight=0,
        active_sessions=0,
        candidate=candidate,
    )
    command = resolved.policy.decide(snapshot)
    assert isinstance(command, ActivateSession if is_session else AdmitRequest)


def test_historical_replay_resolves_to_candidate_driven_absolute_arrival() -> None:
    workload = HistoricalReplayConfig(time_scale=4, max_in_flight_requests=3)
    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )

    assert resolved.limits.max_in_flight == 3
    assert resolved.policy.arrival_mode is ArrivalMode.CANDIDATE_DUE
    assert resolved.policy.next_arrival_ns(
        CandidateRef("first", 0, historical_ns=100_000_000_000)
    ) == 0
    assert resolved.policy.next_arrival_ns(
        CandidateRef("second", 1, historical_ns=104_000_000_000)
    ) == 1_000_000_000


def test_historical_cycle_keeps_due_times_monotonic_from_a_mid_pool_start() -> None:
    arrival = HistoricalArrival(time_scale=1, cycle=True)
    candidates = (
        CandidateRef("middle", 0, historical_ns=140),
        CandidateRef("last", 0, historical_ns=180),
        CandidateRef("first", 1, historical_ns=100),
        CandidateRef("middle", 1, historical_ns=140),
        CandidateRef("last", 1, historical_ns=180),
        CandidateRef("first", 2, historical_ns=100),
    )

    assert [arrival.next_due_ns(candidate) for candidate in candidates] == [
        0,
        40,
        80,
        120,
        160,
        200,
    ]


@pytest.mark.parametrize(
    ("workload", "expected_config", "expected_limits", "arrival_mode"),
    (
        (
            FixedConcurrencyConfig(concurrency=3, duration_s=2),
            {"concurrency": 3, "duration_s": 2.0},
            (3, 0),
            ArrivalMode.CAPACITY,
        ),
        (
            RequestRateConfig(
                request_rate=10,
                arrival=ArrivalKind.POISSON,
                burstiness=1.5,
                max_in_flight_requests=4,
                duration_s=2,
            ),
            {
                "request_rate": 10.0,
                "arrival": "poisson",
                "burstiness": 1.5,
                "max_in_flight_requests": 4,
                "duration_s": 2.0,
            },
            (4, 0),
            ArrivalMode.PERMIT,
        ),
        (
            HistoricalReplayConfig(time_scale=2, max_in_flight_requests=5),
            {"time_scale": 2.0, "max_in_flight_requests": 5},
            (5, 0),
            ArrivalMode.CANDIDATE_DUE,
        ),
    ),
    ids=lambda value: getattr(value, "kind", None),
)
def test_independent_modes_resolve_exact_limits_and_manifest(
    workload, expected_config, expected_limits, arrival_mode
) -> None:
    trial = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )

    manifest = trial.policy.manifest()
    assert (trial.limits.max_in_flight, trial.limits.max_active_sessions) == expected_limits
    assert trial.policy.arrival_mode is arrival_mode
    assert manifest["scheduling_contract_version"] == "2"
    assert manifest["scheduling_policy_hash"] == trial.policy.policy_hash
    assert [binding["order"] for binding in manifest["bindings"]] == list(range(7))
    assert manifest["bindings"][0]["config"] == expected_config
    assert [binding["category"] for binding in manifest["bindings"]] == [
        "workload-controller",
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
    ]


def test_frozen_independent_resolution_does_not_reinvoke_graph_controller() -> None:
    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    bindings[0] = replace(bindings[0], factory=lambda *_args: object())
    resolution = resolve_scheduling_resolution(workload)

    trial = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(tuple(bindings)),
        resolution,
    )

    assert trial.policy.manifest()["bindings"][0]["name"] == "fixed-concurrency"


@pytest.mark.parametrize("workload", _workloads()[-2:], ids=lambda value: value.kind)
def test_session_modes_preserve_limits_identity_and_binding_order(workload) -> None:
    expected = {
        "fixed-active-sessions": (
            (2, 3, 2 * 1024 * 1024),
            (
                "fixed-active-sessions",
                "capacity",
                "not-applicable",
                    "round-robin",
                "fixed",
                "append-actual-output",
                "end-session",
            ),
        ),
        "session-request-rate": (
            (3, 6, 0),
            (
                "session-request-rate",
                "poisson",
                "weighted-ready-vs-new",
                "round-robin",
                "zero",
                "recorded",
                "end-session",
            ),
        ),
    }
    expected_limits, expected_names = expected[workload.kind]
    trial = _resolved(workload)
    manifest = trial.policy.manifest()
    assert (
        trial.limits.max_in_flight,
        trial.limits.max_active_sessions,
        trial.limits.max_context_bytes,
    ) == expected_limits
    assert manifest["scheduling_contract_version"] == "2"
    assert manifest["scheduling_policy_hash"] == trial.policy.policy_hash
    assert [binding["name"] for binding in manifest["bindings"]] == list(expected_names)
    assert [binding["order"] for binding in manifest["bindings"]] == list(
        range(len(expected_names))
    )


@pytest.mark.parametrize("workload", _workloads()[-2:], ids=lambda value: value.kind)
def test_frozen_session_resolution_does_not_reinvoke_graph_controller(workload) -> None:
    bindings = list(workload_plugin_bindings(workload))
    bindings[0] = replace(bindings[0], factory=lambda *_args: object())
    resolution = resolve_scheduling_resolution(workload)

    trial = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(tuple(bindings)),
        resolution,
    )

    assert trial.policy.manifest()["bindings"][0]["name"] == workload.kind


def test_session_policy_runtime_uses_frozen_binding_config() -> None:
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time=FixedThinkTimeConfig(seconds=1),
    )
    graph = ComponentGraph(workload_plugin_bindings(workload))
    changed = workload.model_copy(update={"think_time": FixedThinkTimeConfig(seconds=9)})

    trial = resolve_trial_input(
        "run", "trial", RecordingFeed(), changed, graph
    )

    assert trial.policy.session_think_time_ns(None, None, None) == 1_000_000_000
    manifest = trial.policy.manifest()["bindings"]
    think_time = next(item for item in manifest if item["category"] == "think-time-policy")
    assert think_time["config"]["seconds"] == 1.0


def test_fixed_active_sessions_share_ready_selection_contract() -> None:
    workload = FixedActiveSessionsConfig(
        active_sessions=2,
        max_in_flight_requests=2,
        think_time={"kind": "zero"},
        ready_selection=ReadyDispatch.RANDOM,
        session_reselection_probability=0.25,
    )

    trial = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
        global_seed=17,
        trial_identity="fixed-session-ready-selection",
    )

    ready = trial.policy.ready_selection
    assert ready.mode is ReadyDispatch.RANDOM
    assert ready.session_reselection_probability == 0.25
    assert trial.policy.randomness is not None
    assert next(
        binding for binding in trial.policy.manifest()["bindings"]
        if binding["category"] == "ready-selection-policy"
    )["config"] == {"session_reselection_probability": 0.25}


def test_fixed_active_sessions_use_the_frozen_reselection_probability() -> None:
    frozen = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        session_reselection_probability=0.25,
    )
    changed = frozen.model_copy(update={"session_reselection_probability": 0.75})
    graph = ComponentGraph(workload_plugin_bindings(frozen))

    trial = resolve_trial_input("run", "trial", RecordingFeed(), changed, graph)

    assert trial.policy.ready_selection.session_reselection_probability == 0.25


def test_fixed_active_sessions_validate_reselection_probability() -> None:
    with pytest.raises(ValueError, match="less than or equal to 1"):
        FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time={"kind": "zero"},
            session_reselection_probability=1.01,
        )


def test_append_context_requires_a_bounded_resolved_policy() -> None:
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "append-actual-output", "max_mb": 2},
    )
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "context-policy")
    bindings[index] = replace(
        bindings[index], factory=lambda _value: RecordedContextPolicy()
    )

    with pytest.raises(TypeError, match="must return AppendActualOutputPolicy"):
        resolve_trial_input(
            "run",
            "trial",
            RecordingFeed(),
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_trial_policies_have_stable_identity_and_isolated_state() -> None:
    workload = RequestRateConfig(
        request_rate=5,
        arrival=ArrivalKind.POISSON,
        max_in_flight_requests=2,
    )
    graph = ComponentGraph(workload_plugin_bindings(workload))

    first = resolve_trial_input(
        "run", "warmup", RecordingFeed(), workload, graph
    )
    second = resolve_trial_input(
        "run", "trial", RecordingFeed(), workload, graph
    )

    assert first.policy is not second.policy
    assert first.policy.arrival_mode is ArrivalMode.PERMIT
    assert first.policy.policy_hash != second.policy.policy_hash
    assert [first.policy.next_arrival_ns() for _ in range(3)] != [
        second.policy.next_arrival_ns() for _ in range(3)
    ]
    with pytest.raises(RuntimeError, match="frozen"):
        CONTROLLERS.register("late-controller", lambda *_args: object())
    assert all(
        registry.frozen
        for registry in (
            CONTROLLERS,
            ADMISSION_POLICIES,
            THINK_TIME_POLICIES,
            CONTEXT_POLICIES,
        )
    )


def test_trial_input_reuses_its_explicit_frozen_scheduling_resolution(monkeypatch) -> None:
    workload = RequestRateConfig(
        request_rate=5,
        arrival=ArrivalKind.POISSON,
        max_in_flight_requests=2,
    )
    resolution = resolve_scheduling_resolution(workload)
    graph = ComponentGraph(resolution.bindings)

    def fail_resolve(_name):
        raise AssertionError("frozen scheduling resolution must not resolve registries again")

    monkeypatch.setattr(CONTROLLERS, "resolve", fail_resolve)
    trial = resolve_trial_input(
        "run", "trial", RecordingFeed(), workload, graph, resolution
    )

    assert trial.policy.policy_hash != resolve_trial_input(
        "run", "other", RecordingFeed(), workload, graph, resolution
    ).policy.policy_hash


def test_seeded_policy_identity_and_trial_isolation_survive_manifest_persistence(
    tmp_path,
) -> None:

    def resolve(trial_id: str, seed: int):
        workload = RequestRateConfig(
            request_rate=5,
            arrival=ArrivalKind.POISSON,
            max_in_flight_requests=2,
        )
        return resolve_trial_input(
            "run",
            trial_id,
            RecordingFeed(),
            workload,
            ComponentGraph(workload_plugin_bindings(workload)),
            global_seed=seed,
        )

    first = resolve("trial-a", 19)
    second = resolve("trial-b", 19)
    changed = resolve("trial-c", 20)

    store = PersistedFactIngestion(ResultDatabase(tmp_path / "results.db"))
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    for trial in (first, second, changed):
        store.begin_trial(
            trial.trial_id,
            "run",
            workload_kind="request-rate",
            config={},
            projection_policy={"steady": STEADY_POLICY},
            trial_facts=trial_facts(selection_id=trial.trial_id),
        )
        store.record_trial_scheduling(
            trial.trial_id,
            scheduling_facts=SchedulingFacts(
                SchedulingExecution.MEASURED,
                "2",
                trial.policy.manifest(),
                trial.policy.manifest().get("scheduling_policy_hash"),
            ),
        )

    with sqlite3.connect(tmp_path / "results.db") as connection:
        scheduling_rows = connection.execute(
            "SELECT trial_id, policy_json FROM scheduling_facts ORDER BY trial_id"
        ).fetchall()

    persisted = {trial_id: json.loads(policy_json) for trial_id, policy_json in scheduling_rows}
    assert first.policy is not second.policy
    assert persisted["trial-a"]["scheduling_contract_version"] == "2"
    assert persisted["trial-a"]["scheduling_policy_hash"] != persisted["trial-b"][
        "scheduling_policy_hash"
    ]
    assert persisted["trial-a"]["scheduling_policy_hash"] != persisted["trial-c"][
        "scheduling_policy_hash"
    ]
    assert [
        (binding["category"], binding["name"], binding["version"], binding["order"])
        for binding in persisted["trial-a"]["bindings"]
    ] == [
        ("workload-controller", "request-rate", "1", 0),
        ("arrival-policy", "poisson", "1", 1),
        ("admission-policy", "always-admit", "1", 2),
        ("ready-selection-policy", "not-applicable", "1", 3),
        ("think-time-policy", "not-applicable", "1", 4),
        ("context-policy", "not-applicable", "1", 5),
        ("error-policy", "not-applicable", "1", 6),
    ]
    assert persisted["trial-a"]["randomness"]["global_seed"] == 19
    assert [first.policy.next_arrival_ns() for _ in range(3)] != [
        second.policy.next_arrival_ns() for _ in range(3)
    ]


@pytest.mark.parametrize("kind", ["end-session", "retry-turn", "skip-turn", "abort-trial"])
def test_session_error_policy_is_resolved_through_trial_input(kind) -> None:
    config = _workloads()[-2].model_dump(mode="python")
    config.update(error_policy=kind, max_turn_retries=2)
    trial = _resolved(FixedActiveSessionsConfig.model_validate(config))

    assert trial.policy.error.kind.value == kind
    assert trial.policy.error.max_retries == 2


def test_custom_admission_is_applied_through_the_new_command_seam() -> None:
    class RejectAll:
        def decide(self, snapshot):
            return RejectRequestDecision(snapshot.request_id, "policy-rejected")

    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(
        bindings[index], name="reject-all", version="7", factory=lambda _value: RejectAll()
    )
    resolved = resolve_trial_input(
        "run", "trial", RecordingFeed(), workload, ComponentGraph(tuple(bindings))
    )
    candidate = CandidateRef("unit", 0)

    command = resolved.policy.decide(
        SchedulingSnapshot(
            SnapshotCause.INDEPENDENT_ADMISSION, 0, 0, 0, candidate=candidate
        )
    )

    assert command == RejectRequest(candidate, "policy-rejected")

    default = resolve_trial_input(
        "run",
        "default",
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )
    assert resolved.policy.policy_hash != default.policy.policy_hash


def test_seeded_session_selection_and_error_decisions_are_reproducible() -> None:
    workload = SessionRequestRateConfig(
        request_rate=8,
        max_active_sessions=4,
        max_in_flight_requests=2,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
        session_admission={
            "kind": "weighted-ready-vs-new",
            "ready_weight": 1,
            "new_session_weight": 1,
        },
        error_policy=SessionErrorAction.RETRY_TURN,
        max_turn_retries=1,
    )
    graph = ComponentGraph(workload_plugin_bindings(workload))
    first = resolve_trial_input("run", "one", RecordingFeed(), workload, graph)
    second = resolve_trial_input(
        "run", "two", RecordingFeed(), workload, graph, trial_identity="one"
    )
    pending = CandidateRef("session-new", 0, CandidateKind.SESSION)
    ready = CandidateRef(
        "turn-ready",
        0,
        CandidateKind.TURN,
        session_id="session-ready",
        session_order=0,
    )
    snapshot = SchedulingSnapshot(
        SnapshotCause.SESSION_SELECTION, 0, 0, 0, candidate=pending, ready=(ready,)
    )

    first_sequence = [type(first.policy.decide(snapshot)) for _ in range(8)]
    second_sequence = [type(second.policy.decide(snapshot)) for _ in range(8)]

    assert first.policy.admission is not second.policy.admission
    assert first.policy.ready_selection is not second.policy.ready_selection
    assert first_sequence == second_sequence
    assert set(first_sequence) == {ActivateSession, DispatchTurn}
    failed = AttemptCompletionRef(
        "attempt", 0, CandidateRef("turn", 0, CandidateKind.TURN), succeeded=False
    )
    retry = first.policy.decide(
        SchedulingSnapshot(SnapshotCause.ATTEMPT_COMPLETION, 1, 0, 1, completion=failed)
    )
    exhausted = first.policy.decide(
        SchedulingSnapshot(
            SnapshotCause.ATTEMPT_COMPLETION,
            2,
            0,
            1,
            completion=replace(failed, turn_failures=1),
        )
    )
    assert isinstance(retry, RetryTurn)
    assert isinstance(exhausted, EndSession)


def test_session_selection_supports_ready_only_and_never_counterfeits_request_defer() -> None:
    workload = SessionRequestRateConfig(
        request_rate=8,
        max_active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
        session_admission={
            "kind": "weighted-ready-vs-new",
            "ready_weight": 1,
            "new_session_weight": 1,
        },
    )
    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )
    ready = CandidateRef(
        "turn-ready",
        0,
        CandidateKind.TURN,
        session_id="session-ready",
        session_order=0,
    )

    command = resolved.policy.decide(
        SchedulingSnapshot(
            SnapshotCause.SESSION_SELECTION,
            0,
            0,
            1,
            ready=(ready,),
        )
    )
    assert command == DispatchTurn(ready)

    pending = CandidateRef("session-new", 0, CandidateKind.SESSION)
    with pytest.raises(ValueError, match="no eligible Session command"):
        resolved.policy.decide(
            SchedulingSnapshot(
                SnapshotCause.SESSION_SELECTION,
                0,
                0,
                1,
                candidate=pending,
            )
        )

    with pytest.raises(ValueError, match="no eligible Session command"):
        resolved.policy.decide(
            SchedulingSnapshot(
                SnapshotCause.SESSION_PERMIT,
                0,
                0,
                1,
                candidate=pending,
            )
        )


def test_session_permit_activation_uses_the_closed_session_command() -> None:
    workload = SessionRequestRateConfig(
        request_rate=8,
        max_active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
        session_admission={
            "kind": "weighted-ready-vs-new",
            "ready_weight": 1,
            "new_session_weight": 1,
        },
    )
    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )
    pending = CandidateRef("session-new", 0, CandidateKind.SESSION)

    assert resolved.policy.decide(
        SchedulingSnapshot(
            SnapshotCause.SESSION_PERMIT,
            0,
            0,
            0,
            candidate=pending,
        )
    ) == ActivateSession(pending)


def test_resolved_round_robin_uses_stable_session_order_not_readiness_order() -> None:
    policy = ReadySelectionPolicy(ReadyDispatch.ROUND_ROBIN)
    first = CandidateRef(
        "turn-a", 3, CandidateKind.TURN, session_id="a", session_order=0
    )
    second = CandidateRef(
        "turn-b", 4, CandidateKind.TURN, session_id="b", session_order=1
    )
    third = CandidateRef(
        "turn-c", 2, CandidateKind.TURN, session_id="c", session_order=2
    )

    assert policy.choose((third, first, second)) == first
    policy.commit(first)
    assert policy.choose((third, second)) == second
    policy.commit(second)
    assert policy.choose((first, third)) == third


def test_round_robin_advances_only_after_successful_dispatch() -> None:
    policy = ReadySelectionPolicy(ReadyDispatch.ROUND_ROBIN)
    first = CandidateRef("turn-a", 0, CandidateKind.TURN, session_id="a", session_order=0)
    second = CandidateRef("turn-b", 1, CandidateKind.TURN, session_id="b", session_order=1)

    assert policy.choose((first, second)) == first
    assert policy.choose((first, second)) == first
    policy.commit(first)
    assert policy.choose((first, second)) == second


def test_continuity_preference_extremes_are_consumed_by_one_dispatch() -> None:
    first = CandidateRef("turn-a", 0, CandidateKind.TURN, session_id="a", session_order=0)
    normal = CandidateRef("turn-b", 1, CandidateKind.TURN, session_id="b", session_order=1)
    continued = CandidateRef("turn-c", 2, CandidateKind.TURN, session_id="c", session_order=2)
    continuous = ReadySelectionPolicy(
        ReadyDispatch.ROUND_ROBIN, session_reselection_probability=0
    )
    reselected = ReadySelectionPolicy(
        ReadyDispatch.ROUND_ROBIN, session_reselection_probability=1
    )
    continuous.commit(first)
    reselected.commit(first)

    continuous.offer_continuity(continued)
    reselected.offer_continuity(continued)
    assert continuous.choose((normal, continued)) == continued
    assert reselected.choose((normal, continued)) == normal
    continuous.commit(continued)
    assert continuous.choose((normal, continued)) == normal


def test_retry_preference_is_consumed_without_a_reselection_draw() -> None:
    normal = CandidateRef("turn-a", 0, CandidateKind.TURN, session_id="a", session_order=0)
    retried = CandidateRef("turn-b", 1, CandidateKind.TURN, session_id="b", session_order=1)
    policy = ReadySelectionPolicy(
        ReadyDispatch.ROUND_ROBIN,
        session_reselection_probability=1,
    )

    policy.offer_preference(retried)

    assert policy.choose((normal, retried)) == retried
    policy.commit(retried)
    assert policy.choose((normal, retried)) == normal


def test_successful_final_session_turn_ends_the_session() -> None:
    marker = NotApplicablePolicy("test")
    policy = ResolvedSchedulingPolicy(
        (PluginBinding("controller", "test", "1"),),
        CapacityArrival(1),
        AlwaysAdmit(),
        marker,
        marker,
        marker,
        marker,
    )
    completion = AttemptCompletionRef(
        "attempt",
        0,
        CandidateRef("turn", 0, CandidateKind.TURN, session_id="session"),
        succeeded=True,
    )

    command = policy.decide(
        SchedulingSnapshot(
            SnapshotCause.ATTEMPT_COMPLETION,
            0,
            0,
            1,
            completion=completion,
        )
    )

    assert command == EndSession(completion, SchedulingReason.COMPLETED)


def test_policy_identity_excludes_factories_but_includes_normalized_config() -> None:
    marker = NotApplicablePolicy("test")
    first_binding = PluginBinding(
        "arrival", "rate", "2", config={"seed": 9}, factory=lambda: 1
    )
    second_binding = replace(first_binding, factory=lambda: 2)
    first = ResolvedSchedulingPolicy(
        (first_binding,), CapacityArrival(1), AlwaysAdmit(), marker, marker, marker, marker
    )
    second = ResolvedSchedulingPolicy(
        (second_binding,), CapacityArrival(1), AlwaysAdmit(), marker, marker, marker, marker
    )
    changed = ResolvedSchedulingPolicy(
        (replace(second_binding, config={"seed": 10}),),
        CapacityArrival(1),
        AlwaysAdmit(),
        marker,
        marker,
        marker,
        marker,
    )
    changed_version = ResolvedSchedulingPolicy(
        (replace(second_binding, version="3"),),
        CapacityArrival(1),
        AlwaysAdmit(),
        marker,
        marker,
        marker,
        marker,
    )
    auxiliary = PluginBinding("admission", "always", "1", order=1)
    ordered = ResolvedSchedulingPolicy(
        (replace(first_binding, order=0), auxiliary),
        CapacityArrival(1),
        AlwaysAdmit(),
        marker,
        marker,
        marker,
        marker,
    )
    reversed_input = ResolvedSchedulingPolicy(
        (auxiliary, replace(first_binding, order=0)),
        CapacityArrival(1),
        AlwaysAdmit(),
        marker,
        marker,
        marker,
        marker,
    )
    changed_order = ResolvedSchedulingPolicy(
        (replace(first_binding, order=1), replace(auxiliary, order=0)),
        CapacityArrival(1),
        AlwaysAdmit(),
        marker,
        marker,
        marker,
        marker,
    )

    assert first.policy_hash == second.policy_hash
    assert changed.policy_hash != first.policy_hash
    assert changed_version.policy_hash != first.policy_hash
    assert ordered.policy_hash == reversed_input.policy_hash
    assert changed_order.policy_hash != ordered.policy_hash
    assert first.manifest() == {
        "scheduling_contract_version": "2",
        "scheduling_policy_hash": first.policy_hash,
        "bindings": [
            {
                "category": "arrival",
                "name": "rate",
                "version": "2",
                "config": {"seed": 9},
                "capabilities": {},
                "order": 0,
                "criticality": "required",
            }
        ],
    }


def test_historical_arrival_uses_body_free_candidate_references() -> None:
    workload = HistoricalReplayConfig(time_scale=2, max_in_flight_requests=1)
    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )

    first = CandidateRef("first", 0, historical_ns=1_000)
    second = CandidateRef("second", 0, historical_ns=1_400)

    assert resolved.policy.next_arrival_ns(first) == 0
    assert resolved.policy.next_arrival_ns(second) == 200


def test_session_execution_options_are_frozen() -> None:
    workload = FixedActiveSessionsConfig(
        active_sessions=2,
        max_in_flight_requests=1,
        skip_first_turn=True,
        max_request_turns=3,
        think_time={"kind": "zero"},
        context={"kind": "append-actual-output", "max_mb": 2},
    )
    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )

    assert resolved.policy.session_options.skip_first_turn is True
    assert resolved.policy.session_options.max_request_turns == 3
    assert not hasattr(resolved.policy.session_options, "has_warmed_first_turn")
    with pytest.raises(FrozenInstanceError):
        resolved.policy.session_options.max_request_turns = 4


@pytest.mark.parametrize(
    ("exhaustion", "feed_cycle", "supply_cycle"),
    (
        (ExhaustionPolicy.STOP, False, False),
        (ExhaustionPolicy.STOP, True, False),
        (ExhaustionPolicy.CYCLE, True, True),
    ),
)
def test_session_supply_exhaustion_policy_is_frozen_into_trial_limits(
    exhaustion: ExhaustionPolicy,
    feed_cycle: bool,
    supply_cycle: bool,
) -> None:
    workload = FixedActiveSessionsConfig(
        active_sessions=2,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        duration_s=1 if exhaustion is ExhaustionPolicy.CYCLE else None,
        on_exhaustion=exhaustion,
    )
    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingFeed(FeedPlan(rank_count=3, cycle=feed_cycle)),
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )

    assert resolved.limits.session_supply_count == 3
    assert resolved.limits.session_supply_cycle is supply_cycle


def test_session_cycle_requires_a_finite_trial_duration() -> None:
    with pytest.raises(ValueError, match="Session cycle requires a finite duration"):
        FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time={"kind": "zero"},
            on_exhaustion="cycle",
        )


def test_plugin_reason_values_must_be_safe_diagnostic_identifiers() -> None:
    class HostileAdmission:
        def decide(self, snapshot):
            return RejectRequestDecision(snapshot.request_id, "prompt=TOP-SECRET")

    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(bindings[index], factory=lambda _value: HostileAdmission())
    resolved = resolve_trial_input(
        "run", "trial", RecordingFeed(), workload, ComponentGraph(tuple(bindings))
    )

    with pytest.raises(ValueError, match="admission reason"):
        resolved.policy.decide(
            SchedulingSnapshot(
                SnapshotCause.INDEPENDENT_ADMISSION,
                0,
                0,
                0,
                candidate=CandidateRef("unit", 0),
            )
        )


def test_incompatible_policy_component_fails_during_composition() -> None:
    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(bindings[index], factory=lambda _value: object())

    with pytest.raises(TypeError, match="admission policy must implement decide"):
        resolve_trial_input(
            "run",
            "trial",
            RecordingFeed(),
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_async_policy_component_fails_during_composition() -> None:
    class AsyncAdmission:
        async def decide(self, _snapshot):
            return None

    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(bindings[index], factory=lambda _value: AsyncAdmission())

    with pytest.raises(TypeError, match="decide synchronously"):
        resolve_trial_input(
            "run",
            "trial",
            RecordingFeed(),
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_async_callable_policy_component_fails_during_composition() -> None:
    class AsyncDecision:
        async def __call__(self, _snapshot):
            return None

    class AsyncCallableAdmission:
        decide = AsyncDecision()

    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(
        bindings[index], factory=lambda _value: AsyncCallableAdmission()
    )

    with pytest.raises(TypeError, match="decide synchronously"):
        resolve_trial_input(
            "run",
            "trial",
            RecordingFeed(),
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_custom_plugin_normalized_config_changes_policy_identity() -> None:
    workload = FixedConcurrencyConfig(concurrency=1)
    base = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(base) if item.category == "admission-policy")

    def resolve(threshold: int):
        bindings = list(base)
        bindings[index] = replace(
            bindings[index],
            name="threshold",
            version="4",
            config={"threshold": threshold},
            factory=lambda _value: AlwaysAdmit(),
        )
        return resolve_trial_input(
            "run",
            f"trial-{threshold}",
            RecordingFeed(),
            workload,
            ComponentGraph(tuple(bindings)),
        )

    assert resolve(1).policy.policy_hash != resolve(2).policy.policy_hash
