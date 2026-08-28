from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.config.models import (
    FixedActiveSessionsTrialsConfig,
    HistoricalTrialsConfig,
    OpenLoopTrialsConfig,
    SessionRequestRateTrialsConfig,
)
from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, WorkloadCompilation


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


@pytest.mark.parametrize(
    ("plugin", "config", "expected"),
    (
        (
            "request-rate",
            {
                "request_rate": 12,
                "max_in_flight_requests": 4,
                "measured_candidates_count": 8,
            },
            OpenLoopTrialsConfig,
        ),
        (
            "historical-replay",
            {
                "max_in_flight_requests": "unlimited",
                "measured_candidates_count": 8,
            },
            HistoricalTrialsConfig,
        ),
        (
            "fixed-active-sessions",
            {
                "active_sessions": 2,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "zero"},
                "measured_candidates_count": 8,
            },
            FixedActiveSessionsTrialsConfig,
        ),
        (
            "session-request-rate",
            {
                "request_rate": 4,
                "max_active_sessions": 2,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "zero"},
                "session_admission": {
                    "kind": "weighted-ready-vs-new",
                    "ready_weight": 1,
                    "new_session_weight": 1,
                },
                "measured_candidates_count": 8,
            },
            SessionRequestRateTrialsConfig,
        ),
    ),
)
def test_workload_factory_returns_canonical_planner(plugin, config, expected) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {"name": "load", "plugin": plugin, "config": config}, expected_scope="run"
    )
    compilation = catalog.create_provider(
        activation, "workload", DefinitionCompileContext(Path("facts.sqlite"))
    )

    assert isinstance(compilation, WorkloadCompilation)
    assert isinstance(compilation.trials, expected)
    assert compilation.cancel is None
    assert compilation.retry is None


@pytest.mark.parametrize(
    "plugin",
    (
        "fixed-concurrency",
        "request-rate",
        "historical-replay",
        "fixed-active-sessions",
        "session-request-rate",
    ),
)
def test_workload_schemas_are_strict(plugin) -> None:
    catalog = _catalog()
    descriptor = catalog.resolve(plugin)
    valid = {
        "fixed-concurrency": {"concurrency": 1, "measured_candidates_count": 1},
        "request-rate": {
            "request_rate": 1,
            "max_in_flight_requests": 1,
            "measured_candidates_count": 1,
        },
        "historical-replay": {
            "max_in_flight_requests": "unlimited",
            "measured_candidates_count": 1,
        },
        "fixed-active-sessions": {
            "active_sessions": 1,
            "max_in_flight_requests": 1,
            "think_time": {"kind": "zero"},
            "measured_candidates_count": 1,
        },
        "session-request-rate": {
            "request_rate": 1,
            "max_active_sessions": 1,
            "max_in_flight_requests": 1,
            "think_time": {"kind": "zero"},
            "session_admission": {
                "kind": "weighted-ready-vs-new",
                "ready_weight": 1,
                "new_session_weight": 1,
            },
            "measured_candidates_count": 1,
        },
    }[plugin]
    invalid = {**valid, "unknown": True}
    with pytest.raises(ValidationError) as error:
        catalog.activate(
            {"name": "load", "plugin": plugin, "config": invalid}, expected_scope="run"
        )
    assert any(
        item["type"] == "extra_forbidden" and item["loc"][-1] == "unknown"
        for item in error.value.errors()
    )
    assert descriptor.manifest()["factory"].startswith(descriptor.manifest()["source"] + ".")


def test_workload_roster_is_registered_as_executable_plugins() -> None:
    installed = {item["plugin"]: item for item in _catalog().installed()}
    expected = {
        "fixed-concurrency",
        "request-rate",
        "historical-replay",
        "fixed-active-sessions",
        "session-request-rate",
    }
    assert expected <= installed.keys()
    assert all(
        installed[name]["source"].startswith("perf_benchmark.plugins.workload.")
        for name in expected
    )


@pytest.mark.parametrize(
    ("plugin", "config"),
    (
        (
            "fixed-active-sessions",
            {
                "active_sessions": 3,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "fixed", "seconds": 0.25},
                "context": {"kind": "append-actual-output", "max_mb": 8},
                "skip_first_turn": True,
                "max_request_turns": 4,
                "error_policy": "skip-turn",
                "on_exhaustion": "cycle",
                "ready_selection": "random",
                "session_reselection_probability": 0.75,
                "measured_candidates_count": 8,
                "repetitions": 2,
                "allocation": {
                    "points": "disjoint",
                    "repetitions": "reuse",
                    "on_exhaustion": "fail",
                },
                "max_duration": "3s",
                "stop": {
                    "criteria": [
                        {
                            "metric": "e2e",
                            "statistic": "p95",
                            "operator": "<=",
                            "threshold": "1s",
                        }
                    ]
                },
                "warmup": {"kind": "first-turn", "count": 2, "concurrency": 1},
                "cancel": {"time": {"distribution": "constant", "value": "1s"}},
                "retry": {
                    "max_retries": 1,
                    "reasons": ["timeout"],
                    "backoff": {"distribution": "constant", "value": "1ms"},
                },
            },
        ),
        (
            "session-request-rate",
            {
                "request_rate": 4,
                "arrival": "gamma",
                "burstiness": 2,
                "max_active_sessions": 3,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "fixed", "seconds": 0.25},
                "context": {"kind": "append-actual-output", "max_mb": 8},
                "skip_first_turn": True,
                "max_request_turns": 4,
                "error_policy": "skip-turn",
                "on_exhaustion": "cycle",
                "ready_selection": "random",
                "session_reselection_probability": 0.75,
                "session_admission": {
                    "kind": "weighted-ready-vs-new",
                    "ready_weight": 1,
                    "new_session_weight": 1,
                },
                "measured_candidates_count": 8,
                "repetitions": 2,
                "allocation": {
                    "points": "disjoint",
                    "repetitions": "reuse",
                    "on_exhaustion": "fail",
                },
                "max_duration": "3s",
                "stop": {
                    "criteria": [
                        {
                            "metric": "e2e",
                            "statistic": "p95",
                            "operator": "<=",
                            "threshold": "1s",
                        }
                    ]
                },
                "warmup": {"kind": "first-turn", "count": 2, "concurrency": 1},
                "cancel": {"time": {"distribution": "constant", "value": "1s"}},
                "retry": {
                    "max_retries": 1,
                    "reasons": ["timeout"],
                    "backoff": {"distribution": "constant", "value": "1ms"},
                },
            },
        ),
    ),
)
def test_session_workload_plugins_compile_the_complete_session_contract(
    plugin: str,
    config: dict[str, object],
) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {"name": "session-load", "plugin": plugin, "config": config},
        expected_scope="run",
    )
    compilation = catalog.create_provider(
        activation, "workload", DefinitionCompileContext(Path("facts.sqlite"))
    )
    trials = compilation.trials

    assert trials.context.kind == "append-actual-output"
    assert trials.skip_first_turn is True
    assert trials.max_request_turns == 4
    assert trials.error_policy.value == "skip-turn"
    assert trials.on_exhaustion.value == "cycle"
    assert trials.ready_selection.value == "random"
    assert trials.session_reselection_probability == 0.75
    assert trials.measured_candidates_count.count == 8
    assert trials.repetitions == 2
    assert trials.allocation.points == "disjoint"
    assert trials.allocation.repetitions == "reuse"
    assert trials.allocation.on_exhaustion == "fail"
    assert trials.max_duration == "3s"
    assert trials.stop.criteria[0].metric == "e2e"
    assert compilation.warmup.kind == "first-turn"
    assert compilation.warmup.count == 2
    assert compilation.cancel.time.distribution == "constant"
    assert compilation.retry.max_retries == 1
    assert compilation.retry.reasons == ("timeout",)
    if plugin == "session-request-rate":
        assert trials.arrival.value == "gamma"
        assert trials.burstiness == 2


def test_private_workload_policies_are_not_public_plugin_activations() -> None:
    installed = {item["plugin"] for item in _catalog().installed()}
    private = {
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
        "retry-policy",
        "warmup-planner",
        "trial-planner",
        "workload-controller",
    }
    assert installed.isdisjoint(private)
