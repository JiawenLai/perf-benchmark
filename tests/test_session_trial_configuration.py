from __future__ import annotations

from support import configured_effective_config

from pathlib import Path
import logging

import pytest

from perf_benchmark.application.composition.assembly import build_plugin_graph
from perf_benchmark.application.preparation.workload_preparer import PreparationIntent, WorkloadPreparer
from perf_benchmark.application.preparation.trial_assembly import (
    TrialAssemblyService,
    canonical_execution_workload,
    resolve_warmup_config,
)
from perf_benchmark.config import (
    DatasetConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.scheduling.specs import FixedActiveSessionsConfig, SessionRequestRateConfig


def _config(tmp_path: Path, trials: dict, *, warmup=None):
    source = tmp_path / "sessions.jsonl"
    source.write_text(
        "\n".join(
            '{"id":"conversation-%d","user_key":"user-%d","created":"2026-08-07T10:00:00Z",'
            '"conversations":[{"from":"human","value":"first"},{"from":"gpt","value":"answer"}]}'
            % (index, index)
            for index in range(1, 9)
        )
        + "\n",
        encoding="utf-8",
    )
    return configured_effective_config(
        target=TargetConfig(base_url="http://unused", model="model"),
        dataset=DatasetConfig(
            path=source,
            profile="sharegpt-multi",
            work_dir=tmp_path / "work",
        ),
        trials=trials,
        warmup=warmup,
        results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
    )


def test_fixed_active_sessions_is_a_public_canonical_trial(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        {
            "kind": "fixed-active-sessions",
            "active_sessions": 2,
            "max_in_flight_requests": 4,
            "think_time": {"kind": "zero"},
            "measured_candidates_count": 2,
        },
        warmup={"kind": "first-turn", "count": 1},
    )

    workload = canonical_execution_workload(config)
    assert isinstance(workload, FixedActiveSessionsConfig)
    assert workload.active_sessions == 2
    assert workload.max_in_flight_requests == 4
    graph = build_plugin_graph(
        config,
        profile_binding=resolve_profile_binding("sharegpt-multi", {}),
        input_kind=CanonicalInputKind.CHAT,
    )
    assert graph.plugin("workload").provider.workload.kind == "fixed-active-sessions"
    service = TrialAssemblyService(
        selection=config.selection,
        workload=workload,
        measured_demand=config.trials.measured_candidates_count,
        trial_config=config.trials,
        warmup_config=resolve_warmup_config(workload, config.warmup),
    )
    description = service.describe(run_id="session-run")[0]
    assert description.allocation_capacity == 2
    assert description.workload.active_sessions == 2


def test_fixed_active_sessions_preserve_ready_selection_settings(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        {
            "kind": "fixed-active-sessions",
            "active_sessions": 2,
            "max_in_flight_requests": 2,
            "think_time": {"kind": "zero"},
            "ready_selection": "random",
            "session_reselection_probability": 0.5,
            "measured_candidates_count": 2,
        },
    )

    workload = canonical_execution_workload(config)
    assert isinstance(workload, FixedActiveSessionsConfig)
    assert workload.ready_selection.value == "random"
    assert workload.session_reselection_probability == 0.5


def test_session_request_rate_uses_active_session_capacity(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        {
            "kind": "session-request-rate",
            "request_rate": 3,
            "max_active_sessions": 5,
            "max_in_flight_requests": 6,
            "think_time": {"kind": "fixed", "seconds": 0.5},
            "session_admission": {
                "kind": "weighted-ready-vs-new",
                "ready_weight": 1,
                "new_session_weight": 1,
            },
            "measured_candidates_count": "x2",
        },
    )

    workload = canonical_execution_workload(config)
    assert isinstance(workload, SessionRequestRateConfig)
    assert workload.max_active_sessions == 5
    assert workload.max_in_flight_requests == 6
    service = TrialAssemblyService(
        selection=config.selection,
        workload=workload,
        measured_demand=config.trials.measured_candidates_count,
        trial_config=config.trials,
        warmup_config=resolve_warmup_config(workload, config.warmup),
    )
    description = service.describe(run_id="session-rate-run")[0]
    assert description.allocation_capacity == 5
    assert description.workload.max_active_sessions == 5


def test_session_exhaustion_policy_is_explicit_and_requires_cycle_duration(
    tmp_path: Path,
) -> None:
    stop = _config(
        tmp_path,
        {
            "kind": "fixed-active-sessions",
            "active_sessions": 1,
            "max_in_flight_requests": 1,
            "think_time": {"kind": "zero"},
            "measured_candidates_count": 1,
            "on_exhaustion": "stop",
        },
    )
    assert canonical_execution_workload(stop).on_exhaustion.value == "stop"

    with pytest.raises(ValueError, match="Session cycle requires trials.max_duration"):
        _config(
            tmp_path,
            {
                "kind": "fixed-active-sessions",
                "active_sessions": 1,
                "max_in_flight_requests": 1,
                "think_time": {"kind": "zero"},
                "measured_candidates_count": 1,
                "on_exhaustion": "cycle",
            },
        )

    cycling = _config(
        tmp_path,
        {
            "kind": "fixed-active-sessions",
            "active_sessions": 1,
            "max_in_flight_requests": 1,
            "think_time": {"kind": "zero"},
            "measured_candidates_count": 1,
            "max_duration": "1s",
            "on_exhaustion": "cycle",
        },
    )
    assert canonical_execution_workload(cycling).on_exhaustion.value == "cycle"


@pytest.mark.parametrize(
    "update",
    (
        {
            "slo": {
                "criteria": [
                    {"metric": "ttft", "statistic": "p95", "operator": "<=", "threshold": "1s"}
                ]
            }
        },
        {"warmup": {"kind": "request-count", "count": 1}},
    ),
)
def test_session_trials_reject_independent_only_planning_controls(
    tmp_path: Path, update: dict
) -> None:
    trials = {
        "kind": "fixed-active-sessions",
        "active_sessions": 2,
        "max_in_flight_requests": 2,
        "think_time": {"kind": "zero"},
        "measured_candidates_count": 2,
    }
    if "slo" in update:
        trials["slo"] = update["slo"]
    with pytest.raises(ValueError):
        _config(
            tmp_path,
            trials,
            warmup=update.get("warmup"),
        )


@pytest.mark.asyncio
async def test_workload_preparer_materializes_session_trial_from_public_config(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        {
            "kind": "fixed-active-sessions",
            "active_sessions": 2,
            "max_in_flight_requests": 2,
            "think_time": {"kind": "zero"},
            "measured_candidates_count": 2,
        },
        warmup={"kind": "disabled"},
    )

    async def unexpected_preflight(*_args, **_kwargs):
        raise AssertionError("configured target model must not require preflight")

    async def diagnostics(_graph, _api_key):
        return {}

    plan = await WorkloadPreparer(
        preflight_model=unexpected_preflight,
        probe_server_diagnostics=diagnostics,
    ).prepare(PreparationIntent(config))
    try:
        assert plan.route.unit_kind == "session"
        trial = plan.trial_run.next_entry()
        assert trial is not None
        assert isinstance(trial.plan.workload, FixedActiveSessionsConfig)
        assert trial.selection.prepared_workload is not None
        assert trial.selection.prepared_workload.artifact_identity
    finally:
        plan.trial_run.release_artifacts()
        plan.scope.release()


@pytest.mark.asyncio
@pytest.mark.parametrize(("capacity", "warns"), ((8, False), (10, True)))
async def test_session_capacity_population_warning_uses_actual_counts(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capacity: int,
    warns: bool,
) -> None:
    config = _config(
        tmp_path,
        {
            "kind": "fixed-active-sessions",
            "active_sessions": capacity,
            "max_in_flight_requests": 2,
            "think_time": {"kind": "zero"},
            "measured_candidates_count": 2,
        },
        warmup={"kind": "disabled"},
    )

    async def unexpected_preflight(*_args, **_kwargs):
        raise AssertionError("configured target model must not require preflight")

    async def diagnostics(_graph, _api_key):
        return {}

    with caplog.at_level(logging.WARNING):
        plan = await WorkloadPreparer(
            preflight_model=unexpected_preflight,
            probe_server_diagnostics=diagnostics,
        ).prepare(PreparationIntent(config))
    try:
        warning = (
            "active_session_capacity_exceeds_population "
            f"configured_capacity={capacity} source_session_population=8 "
            "executable_session_population=8"
        )
        assert (warning in caplog.messages) is warns
    finally:
        plan.trial_run.release_artifacts()
        plan.scope.release()
