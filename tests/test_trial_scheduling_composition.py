from __future__ import annotations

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
from perf_benchmark.application.scheduling import resolve_trial_input, workload_plugin_bindings
from perf_benchmark.config import (
    DatasetConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FixedThinkTimeConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import ArrivalKind, ReadyDispatch, SessionErrorAction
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
    BoundedCursorAdapter,
    CapacityArrival,
    CandidateRef,
    CandidateKind,
    CompleteRequest,
    DeferRequest,
    DispatchTurn,
    EndSession,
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
from perf_benchmark.results.store import SchedulingExecution, SqliteResultStore


class RecordingCursor:
    def __init__(self) -> None:
        self.calls: list[tuple[int, int]] = []

    def fetch_units(self, max_units: int, max_bytes: int):
        self.calls.append((max_units, max_bytes))
        return ()

    def exhausted(self) -> bool:
        return True


class AsyncRecordingCursor(RecordingCursor):
    async def fetch_units_async(self, max_units: int, max_bytes: int):
        await asyncio.sleep(0)
        self.calls.append((max_units, max_bytes))
        return ()


def test_trial_contract_is_immutable_bounded_and_body_free() -> None:
    cursor = RecordingCursor()
    bounded = BoundedCursorAdapter(cursor, max_units=2, max_bytes=1024)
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
    trial = TrialInput("run-1", "trial-1", bounded, policy, None, 5_000, limits)

    assert bounded.fetch_units(99) == ()
    assert cursor.calls == [(2, 1024)]
    assert snapshot.candidate == candidate
    assert trial.limits.max_buffered_bytes == 1024
    with pytest.raises(FrozenInstanceError):
        trial.trial_id = "changed"

    commands = (
        ActivateSession(candidate),
        AdmitRequest(candidate),
        DeferRequest(candidate, 20, SchedulingReason.ADMISSION_DEFERRED),
        RejectRequest(candidate, SchedulingReason.ADMISSION_REJECTED),
        DispatchTurn(candidate),
        CompleteRequest(completion),
        RetryTurn(completion),
        AdvanceSession(completion),
        EndSession(completion, SchedulingReason.SESSION_ERROR_POLICY),
        AbortTrial(completion, SchedulingReason.SESSION_ERROR_POLICY),
    )
    forbidden = {"prompt", "response", "payload", "callback", "task", "cursor"}
    for value in (candidate, completion, snapshot, *commands):
        assert forbidden.isdisjoint(field.name for field in fields(value))

    for command_type, arguments in (
        (RejectRequest, (candidate, "prompt=TOP-SECRET")),
        (EndSession, (completion, "response=TOP-SECRET")),
        (AbortTrial, (completion, "payload=TOP-SECRET")),
    ):
        with pytest.raises(TypeError, match="SchedulingReason"):
            command_type(*arguments)
    with pytest.raises(ValueError, match="due_ns"):
        DeferRequest(candidate, -1, SchedulingReason.ADMISSION_DEFERRED)


@pytest.mark.asyncio
async def test_bounded_cursor_caps_async_fetches_without_falling_back_to_sync() -> None:
    cursor = AsyncRecordingCursor()
    bounded = BoundedCursorAdapter(cursor, max_units=2, max_bytes=1024)

    assert await bounded.fetch_units_async(99, 4096) == ()
    assert cursor.calls == [(2, 1024)]
    assert not hasattr(bounded, "cursor")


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
                "seed": 17,
            },
        ),
    )


def _resolved(tmp_path, workload, first_turn_state=None):
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    return resolve_trial_input(
        "run",
        workload.kind,
        RecordingCursor(),
        dataset,
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
        first_turn_state,
    )


def _warmable_session_workloads():
    workloads = []
    for workload in _workloads()[-2:]:
        config = workload.model_dump(mode="python")
        config.update(
            context={"kind": "append-actual-output", "max_mb": 2},
            warmup_first_turn=True,
            skip_first_turn=True,
            max_request_turns=3,
        )
        workloads.append(type(workload).model_validate(config))
    return tuple(workloads)


@pytest.mark.parametrize("workload", _workloads(), ids=lambda value: value.kind)
def test_all_workload_modes_resolve_to_one_frozen_trial_input(tmp_path, workload) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "data.jsonl",
        work_dir=tmp_path / "work",
        prefetch_units=7,
        prefetch_mb=3,
    )
    graph = ComponentGraph(workload_plugin_bindings(workload))

    resolved = resolve_trial_input(
        run_id="run-1",
        trial_id="trial-1",
        cursor=RecordingCursor(),
        dataset=dataset,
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


def test_historical_replay_resolves_to_candidate_driven_absolute_arrival(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = HistoricalReplayConfig(time_scale=4, max_in_flight_requests=3)
    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingCursor(),
        dataset,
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


@pytest.mark.parametrize(
    ("workload", "expected_config", "expected_limits", "arrival_mode", "policy_hash"),
    (
        (
            FixedConcurrencyConfig(concurrency=3, duration_s=2),
            {"concurrency": 3, "duration_s": 2.0},
            (3, 0),
            ArrivalMode.CAPACITY,
            "2c664af706b1d1e573bad0c2050d4f839fd736275aed1dce8cd03483fda32887",
        ),
        (
            RequestRateConfig(
                request_rate=10,
                arrival=ArrivalKind.POISSON,
                burstiness=1.5,
                seed=19,
                max_in_flight_requests=4,
                duration_s=2,
            ),
            {
                "request_rate": 10.0,
                "arrival": "poisson",
                "burstiness": 1.5,
                "seed": 19,
                "max_in_flight_requests": 4,
                "duration_s": 2.0,
            },
            (4, 0),
            ArrivalMode.PERMIT,
            "b1ec9c2b9d09d9b2c9a7fa7a8d244cc7278fd0c184f06fcecabb0933d9235818",
        ),
        (
            HistoricalReplayConfig(time_scale=2, max_in_flight_requests=5),
            {"time_scale": 2.0, "max_in_flight_requests": 5},
            (5, 0),
            ArrivalMode.CANDIDATE_DUE,
            "32af16b023f64ea9afdf6725d872ebcc7622e41bb6edac5ce802139f75d8135b",
        ),
    ),
    ids=lambda value: getattr(value, "kind", None),
)
def test_independent_modes_resolve_exact_limits_and_manifest(
    tmp_path, workload, expected_config, expected_limits, arrival_mode, policy_hash
) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")

    trial = resolve_trial_input(
        "run",
        "trial",
        RecordingCursor(),
        dataset,
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )

    manifest = trial.policy.manifest()
    assert (trial.limits.max_in_flight, trial.limits.max_active_sessions) == expected_limits
    assert trial.policy.arrival_mode is arrival_mode
    assert manifest["scheduling_contract_version"] == "2"
    assert manifest["scheduling_policy_hash"] == trial.policy.policy_hash == policy_hash
    assert [binding["order"] for binding in manifest["bindings"]] == [0, 1]
    assert manifest["bindings"][0]["config"] == expected_config
    assert manifest["bindings"][1]["config"] == {}


def test_independent_controller_requires_its_typed_mode_adapter(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    bindings[0] = replace(bindings[0], factory=lambda *_args: object())

    with pytest.raises(TypeError, match="fixed-concurrency controller must return"):
        resolve_trial_input(
            "run",
            "trial",
            RecordingCursor(),
            dataset,
            workload,
            ComponentGraph(tuple(bindings)),
        )


@pytest.mark.parametrize("workload", _workloads()[-2:], ids=lambda value: value.kind)
def test_session_modes_preserve_limits_identity_and_binding_order(tmp_path, workload) -> None:
    expected = {
        "fixed-active-sessions": (
            (2, 3, 2 * 1024 * 1024),
            "c09cf8dcf5da0474b569d21849216b2edf8db34a8410ce7494d85f1d3f51b7b1",
            ("fixed-active-sessions", "fixed", "append-actual-output", "end-session"),
        ),
        "session-request-rate": (
            (3, 6, 0),
            "c14677f98c6aa234a7238c16eb35f7457b50f829e78c9fd80000533ed7fc9b85",
            ("session-request-rate", "zero", "recorded", "end-session", "weighted-ready-vs-new"),
        ),
    }
    expected_limits, expected_hash, expected_names = expected[workload.kind]
    trial = _resolved(tmp_path, workload)
    manifest = trial.policy.manifest()
    assert (
        trial.limits.max_in_flight,
        trial.limits.max_active_sessions,
        trial.limits.max_context_bytes,
    ) == expected_limits
    assert manifest["scheduling_contract_version"] == "2"
    assert manifest["scheduling_policy_hash"] == trial.policy.policy_hash == expected_hash
    assert [binding["name"] for binding in manifest["bindings"]] == list(expected_names)
    assert [binding["order"] for binding in manifest["bindings"]] == list(
        range(len(expected_names))
    )


@pytest.mark.parametrize(
    "workload", _workloads()[-2:], ids=lambda value: value.kind
)
def test_session_controller_requires_its_typed_mode_adapter(tmp_path, workload) -> None:
    expected_type = {
        "fixed-active-sessions": "FixedActiveSessionsResolutionInput",
        "session-request-rate": "SessionRequestRateResolutionInput",
    }[workload.kind]
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    bindings = list(workload_plugin_bindings(workload))
    bindings[0] = replace(bindings[0], factory=lambda *_args: object())

    with pytest.raises(
        TypeError, match=rf"{workload.kind} controller must return {expected_type}"
    ):
        resolve_trial_input(
            "run",
            "trial",
            RecordingCursor(),
            dataset,
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_session_policy_runtime_uses_frozen_binding_config(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time=FixedThinkTimeConfig(seconds=1),
    )
    graph = ComponentGraph(workload_plugin_bindings(workload))
    changed = workload.model_copy(update={"think_time": FixedThinkTimeConfig(seconds=9)})

    trial = resolve_trial_input(
        "run", "trial", RecordingCursor(), dataset, changed, graph
    )

    assert trial.policy.session_think_time_ns(None, None, None) == 1_000_000_000
    assert trial.policy.manifest()["bindings"][1]["config"]["seconds"] == 1.0


def test_append_context_requires_a_bounded_resolved_policy(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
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
            RecordingCursor(),
            dataset,
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_trial_policies_have_stable_identity_and_isolated_state(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = RequestRateConfig(
        request_rate=5,
        arrival=ArrivalKind.POISSON,
        seed=19,
        max_in_flight_requests=2,
    )
    graph = ComponentGraph(workload_plugin_bindings(workload))

    first = resolve_trial_input(
        "run", "warmup", RecordingCursor(), dataset, workload, graph
    )
    second = resolve_trial_input(
        "run", "trial", RecordingCursor(), dataset, workload, graph
    )

    assert first.policy is not second.policy
    assert first.policy.arrival_mode is ArrivalMode.PERMIT
    assert first.policy.policy_hash == second.policy.policy_hash
    assert [first.policy.next_arrival_ns() for _ in range(3)] == [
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


def test_seeded_policy_identity_and_trial_isolation_survive_manifest_persistence(
    tmp_path,
) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")

    def resolve(trial_id: str, seed: int):
        workload = RequestRateConfig(
            request_rate=5,
            arrival=ArrivalKind.POISSON,
            seed=seed,
            max_in_flight_requests=2,
        )
        return resolve_trial_input(
            "run",
            trial_id,
            RecordingCursor(),
            dataset,
            workload,
            ComponentGraph(workload_plugin_bindings(workload)),
        )

    first = resolve("trial-a", 19)
    second = resolve("trial-b", 19)
    changed = resolve("trial-c", 20)

    store = SqliteResultStore(tmp_path / "results.db")
    store.begin_run("run", effective_config={}, manifest={"scheduling": {}})
    for trial in (first, second, changed):
        store.record_trial_scheduling(
            "run",
            trial.trial_id,
            execution=SchedulingExecution.MEASURED,
            policy_manifest=trial.policy.manifest(),
        )

    with sqlite3.connect(tmp_path / "results.db") as connection:
        manifest = json.loads(
            connection.execute(
                "SELECT manifest_json FROM runs WHERE run_id='run'"
            ).fetchone()[0]
        )

    persisted = {
        trial_id: value["measured"]
        for trial_id, value in manifest["scheduling"].items()
    }
    assert first.policy is not second.policy
    assert persisted["trial-a"]["scheduling_contract_version"] == "2"
    assert persisted["trial-a"]["scheduling_policy_hash"] == persisted["trial-b"][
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
        ("admission-policy", "always-admit", "1", 1),
    ]
    assert persisted["trial-a"]["bindings"][0]["config"]["seed"] == 19
    assert [first.policy.next_arrival_ns() for _ in range(3)] == [
        second.policy.next_arrival_ns() for _ in range(3)
    ]


@pytest.mark.parametrize(
    "workload", _warmable_session_workloads(),
    ids=lambda workload: workload.kind,
)
def test_session_warmup_and_measured_trial_have_isolated_policy_instances(
    tmp_path, workload
) -> None:
    class FirstTurnState:
        def load(self, unit_id: str) -> str:
            return f"warm-{unit_id}"

    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    graph = ComponentGraph(workload_plugin_bindings(workload))

    warmup = resolve_trial_input(
        "run", "warmup", RecordingCursor(), dataset, workload, graph
    )
    measured = resolve_trial_input(
        "run",
        "measured",
        RecordingCursor(),
        dataset,
        workload,
        graph,
        FirstTurnState(),
    )

    assert warmup.policy is not measured.policy
    assert warmup.policy.ready_selection is not measured.policy.ready_selection
    assert warmup.policy.think_time is not measured.policy.think_time
    assert warmup.policy.error is not measured.policy.error
    assert warmup.policy.session_options.has_warmed_first_turn is False
    assert measured.policy.session_options.has_warmed_first_turn is True
    assert (
        measured.policy.session_options.skip_first_turn,
        measured.policy.session_options.max_request_turns,
    ) == (True, 3)
    assert warmup.policy.policy_hash != measured.policy.policy_hash
    assert warmup.policy.manifest()["bindings"][0]["config"][
        "has_warmed_first_turn"
    ] is False
    assert measured.policy.manifest()["bindings"][0]["config"][
        "has_warmed_first_turn"
    ] is True


@pytest.mark.parametrize("kind", ["end-session", "retry-turn", "skip-turn", "abort-trial"])
def test_session_error_policy_is_resolved_through_trial_input(tmp_path, kind) -> None:
    config = _workloads()[-2].model_dump(mode="python")
    config.update(error_policy=kind, max_turn_retries=2)
    trial = _resolved(
        tmp_path, FixedActiveSessionsConfig.model_validate(config)
    )

    assert trial.policy.error.kind.value == kind
    assert trial.policy.error.max_retries == 2


def test_custom_admission_is_applied_through_the_new_command_seam(tmp_path) -> None:
    class RejectAll:
        def decide(self, snapshot):
            return RejectRequestDecision(snapshot.request_id, "policy-rejected")

    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(
        bindings[index], name="reject-all", version="7", factory=lambda _value: RejectAll()
    )
    resolved = resolve_trial_input(
        "run", "trial", RecordingCursor(), dataset, workload, ComponentGraph(tuple(bindings))
    )
    candidate = CandidateRef("unit", 0)

    command = resolved.policy.decide(
        SchedulingSnapshot(
            SnapshotCause.INDEPENDENT_ADMISSION, 0, 0, 0, candidate=candidate
        )
    )

    assert command == RejectRequest(candidate, SchedulingReason.ADMISSION_REJECTED)

    default = resolve_trial_input(
        "run",
        "default",
        RecordingCursor(),
        dataset,
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )
    assert resolved.policy.policy_hash != default.policy.policy_hash


def test_seeded_session_selection_and_error_decisions_are_reproducible(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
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
            "seed": 23,
        },
        error_policy=SessionErrorAction.RETRY_TURN,
        max_turn_retries=1,
    )
    graph = ComponentGraph(workload_plugin_bindings(workload))
    first = resolve_trial_input("run", "one", RecordingCursor(), dataset, workload, graph)
    second = resolve_trial_input("run", "two", RecordingCursor(), dataset, workload, graph)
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


def test_session_selection_supports_ready_only_and_never_counterfeits_request_defer(
    tmp_path,
) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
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
        RecordingCursor(),
        dataset,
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


def test_session_permit_activation_uses_the_closed_session_command(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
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
        RecordingCursor(),
        dataset,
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
    assert policy.choose((third, second)) == second
    assert policy.choose((first, third)) == third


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


def test_historical_arrival_uses_body_free_candidate_references(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = HistoricalReplayConfig(time_scale=2, max_in_flight_requests=1)
    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingCursor(),
        dataset,
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
    )

    first = CandidateRef("first", 0, historical_ns=1_000)
    second = CandidateRef("second", 0, historical_ns=1_400)

    assert resolved.policy.next_arrival_ns(first) == 0
    assert resolved.policy.next_arrival_ns(second) == 200


def test_session_execution_options_and_warmed_context_state_are_frozen(tmp_path) -> None:
    class FirstTurnState:
        def load(self, unit_id: str) -> str:
            return f"warm-{unit_id}"

    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = FixedActiveSessionsConfig(
        active_sessions=2,
        max_in_flight_requests=1,
        skip_first_turn=True,
        max_request_turns=3,
        think_time={"kind": "zero"},
        context={"kind": "append-actual-output", "max_mb": 2},
    )
    first_turn_state = FirstTurnState()

    resolved = resolve_trial_input(
        "run",
        "trial",
        RecordingCursor(),
        dataset,
        workload,
        ComponentGraph(workload_plugin_bindings(workload)),
        first_turn_state,
    )

    assert resolved.policy.session_options.skip_first_turn is True
    assert resolved.policy.session_options.max_request_turns == 3
    assert resolved.policy.session_options.has_warmed_first_turn is True
    with pytest.raises(FrozenInstanceError):
        resolved.policy.session_options.max_request_turns = 4


def test_plugin_reason_values_cannot_leak_into_commands(tmp_path) -> None:
    class HostileAdmission:
        def decide(self, snapshot):
            return RejectRequestDecision(snapshot.request_id, "prompt=TOP-SECRET")

    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(bindings[index], factory=lambda _value: HostileAdmission())
    resolved = resolve_trial_input(
        "run", "trial", RecordingCursor(), dataset, workload, ComponentGraph(tuple(bindings))
    )

    command = resolved.policy.decide(
        SchedulingSnapshot(
            SnapshotCause.INDEPENDENT_ADMISSION,
            0,
            0,
            0,
            candidate=CandidateRef("unit", 0),
        )
    )

    assert command.reason is SchedulingReason.ADMISSION_REJECTED
    assert "TOP-SECRET" not in repr(command)


def test_incompatible_policy_component_fails_during_composition(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(bindings[index], factory=lambda _value: object())

    with pytest.raises(TypeError, match="admission policy must implement decide"):
        resolve_trial_input(
            "run",
            "trial",
            RecordingCursor(),
            dataset,
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_async_policy_component_fails_during_composition(tmp_path) -> None:
    class AsyncAdmission:
        async def decide(self, _snapshot):
            return None

    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
    workload = FixedConcurrencyConfig(concurrency=1)
    bindings = list(workload_plugin_bindings(workload))
    index = next(i for i, item in enumerate(bindings) if item.category == "admission-policy")
    bindings[index] = replace(bindings[index], factory=lambda _value: AsyncAdmission())

    with pytest.raises(TypeError, match="decide synchronously"):
        resolve_trial_input(
            "run",
            "trial",
            RecordingCursor(),
            dataset,
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_async_callable_policy_component_fails_during_composition(tmp_path) -> None:
    class AsyncDecision:
        async def __call__(self, _snapshot):
            return None

    class AsyncCallableAdmission:
        decide = AsyncDecision()

    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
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
            RecordingCursor(),
            dataset,
            workload,
            ComponentGraph(tuple(bindings)),
        )


def test_custom_plugin_normalized_config_changes_policy_identity(tmp_path) -> None:
    dataset = DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work")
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
            RecordingCursor(),
            dataset,
            workload,
            ComponentGraph(tuple(bindings)),
        )

    assert resolve(1).policy.policy_hash != resolve(2).policy.policy_hash
