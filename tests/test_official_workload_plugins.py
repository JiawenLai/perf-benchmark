from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.config.models import (
    FixedActiveSessionsTrialsConfig,
    HistoricalTrialsConfig,
    OpenLoopTrialsConfig,
    SessionRequestRateTrialsConfig,
)
from perf_benchmark.plugin_catalog import IndependentPluginCatalog
from perf_benchmark.plugins import register
from perf_benchmark.plugins.contracts import DefinitionCompileContext, WorkloadCompilation


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


@pytest.mark.parametrize(
    ("plugin", "config", "expected"),
    (
        (
            "builtin/request-rate",
            {
                "request_rate": 12,
                "max_in_flight_requests": 4,
                "measured_candidates_count": 8,
            },
            OpenLoopTrialsConfig,
        ),
        (
            "builtin/historical-replay",
            {
                "max_in_flight_requests": "unlimited",
                "measured_candidates_count": 8,
            },
            HistoricalTrialsConfig,
        ),
        (
            "builtin/fixed-active-sessions",
            {
                "active_sessions": 2,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "zero"},
                "measured_candidates_count": 8,
            },
            FixedActiveSessionsTrialsConfig,
        ),
        (
            "builtin/session-request-rate",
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
def test_official_workload_factory_returns_canonical_planner(plugin, config, expected) -> None:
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
        "builtin/fixed-concurrency",
        "builtin/request-rate",
        "builtin/historical-replay",
        "builtin/fixed-active-sessions",
        "builtin/session-request-rate",
    ),
)
def test_workload_schemas_are_strict(plugin) -> None:
    catalog = _catalog()
    descriptor = catalog.resolve(plugin)
    with pytest.raises(ValidationError):
        catalog.activate(
            {
                "name": "load",
                "plugin": plugin,
                "config": {"measured_candidates_count": 1, "unknown": True},
            },
            expected_scope="run",
        )
    assert descriptor.manifest()["factory"]


def test_workload_roster_is_registered_as_executable_plugins() -> None:
    installed = {item["plugin"]: item for item in _catalog().installed()}
    expected = {
        "builtin/fixed-concurrency",
        "builtin/request-rate",
        "builtin/historical-replay",
        "builtin/fixed-active-sessions",
        "builtin/session-request-rate",
    }
    assert expected <= installed.keys()
    assert all(
        installed[name]["source"].startswith("perf_benchmark.plugins.workload.")
        for name in expected
    )
