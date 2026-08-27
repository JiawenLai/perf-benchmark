from __future__ import annotations

import csv
import inspect
import json
import sqlite3
from pathlib import Path

import pytest

from result_facts_support import STEADY_POLICY, run_facts, trial_facts
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.contracts import (
    DefinitionCompileContext,
    ExporterDefinition,
    ReporterDefinition,
    SinkDefinition,
)
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.reports import ReportQueryService, STATISTICS_COLUMNS
from perf_benchmark.results.schema import ResultDatabase


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def _trial_database(path: Path, *, status: str = "completed") -> Path:
    database = ResultDatabase(path)
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run(
        "run-a",
        effective_config={"target": {"model": "model-a"}},
        run_facts=run_facts(route={"platform": "test", "tool_version": "delivery"}),
    )
    ingestion.begin_trial(
        "run-a-trial-0001",
        "run-a",
        workload_kind="fixed-concurrency",
        config={"concurrency": 2},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="run-a-selection"),
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE runs SET status=?, completed_at=CURRENT_TIMESTAMP WHERE run_id=?",
            (status, "run-a"),
        )
        connection.execute(
            "UPDATE trials SET status=?, completed_at=CURRENT_TIMESTAMP WHERE trial_id=?",
            ("running" if status == "interrupted" else status, "run-a-trial-0001"),
        )
        connection.execute(
            "INSERT INTO trial_windows VALUES (?, 'overall', 0, 100, 100, 1, NULL, ?)",
            ("run-a-trial-0001", FORMULA_VERSION),
        )
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
            "availability,unavailable_reason) VALUES "
            "(?,'trial','','overall','request_throughput','value',4.0,'req/s',?,'available',NULL)",
            ("run-a-trial-0001", FORMULA_VERSION),
        )
    return path


DELIVERY_CASES = [
    ("console-reporter", "reporter", {}),
    ("html-exporter", "exporter", {"output": "report.html"}),
    ("csv-exporter", "exporter", {"output": "report.csv"}),
    ("requests-csv-exporter", "exporter", {"output": "requests.csv"}),
    ("xlsx-exporter", "exporter", {"output": "report.xlsx"}),
    ("mysql-result-sink", "result-sink", {}),
]


@pytest.mark.parametrize(
    ("plugin", "contract", "config"),
    DELIVERY_CASES,
)
def test_delivery_plugins_have_executable_factories(
    tmp_path: Path, plugin: str, contract: str, config: dict[str, object]
) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {"name": plugin.rsplit("/", 1)[-1], "plugin": plugin, "config": config},
        expected_scope="execution",
    )
    provider = catalog.create_provider(
        activation, contract, DefinitionCompileContext(tmp_path / "facts.sqlite")
    )

    if contract == "exporter":
        assert isinstance(provider, ExporterDefinition)
        assert callable(provider.trial_renderer)
    elif contract == "reporter":
        assert isinstance(provider, ReporterDefinition)
        assert callable(provider.renderer)
    elif contract == "result-sink":
        assert isinstance(provider, SinkDefinition)
        assert callable(provider.builder)
    else:
        raise AssertionError(f"unexpected contract {contract!r}")
    source_module = (
        f"perf_benchmark.plugins.delivery.{plugin.removeprefix('').replace('-', '_')}"
    )
    assert activation.manifest["source"] == source_module
    assert activation.manifest["factory"].startswith(source_module + ".")


def test_delivery_conformance_cases_cover_every_installed_installed_identity() -> None:
    installed = {
        item["plugin"]
        for item in _catalog().installed()
        if item["source"].startswith("perf_benchmark.plugins.delivery.")
    }
    assert installed == {plugin for plugin, _contract, _config in DELIVERY_CASES}


def test_delivery_activation_is_strict() -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        catalog.activate(
            {
                "name": "reporter",
                "plugin": "console-reporter",
                "config": {"unknown": True},
            },
            expected_scope="execution",
        )


def test_csv_exporter_plugin_owns_trial_statistics_csv_layout(tmp_path: Path) -> None:
    """Seam: csv-exporter ExporterDefinition.trial_renderer owns CSV layout."""

    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "csv",
            "plugin": "csv-exporter",
            "config": {"output": str(tmp_path / "unused.csv")},
        },
        expected_scope="execution",
    )
    provider = catalog.create_provider(
        activation, "exporter", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert isinstance(provider, ExporterDefinition)
    renderer_module = inspect.getmodule(provider.trial_renderer)
    assert renderer_module is not None
    assert renderer_module.__name__.startswith(
        "perf_benchmark.plugins.delivery.csv_exporter"
    ), "csv-exporter must own trial CSV layout inside its plugin package"

    database = _trial_database(tmp_path / "results.db", status="interrupted")
    output = tmp_path / "trial.csv"
    provider.trial_renderer(ReportQueryService(database), "run-a-trial-0001", output)

    rows = list(csv.reader(output.open(encoding="utf-8", newline="")))
    assert rows[0] == [
        "AUDIT ONLY",
        "interrupted experiment; incomplete results are not valid performance conclusions",
    ]
    assert rows[1] == []
    assert tuple(rows[2]) == STATISTICS_COLUMNS
    assert any(
        row[5] == "request_throughput" and row[6] == "value" and row[7] == "4.0"
        for row in rows[3:]
    )


def test_multi_provider_delivery_activations_retain_definition_order(tmp_path: Path) -> None:
    from perf_benchmark.application.components import create_run_snapshot
    from perf_benchmark.config.benchmark_definition import compile_mapping
    from perf_benchmark.datasets.preparation.routes import resolve_profile_binding

    (tmp_path / "requests.jsonl").write_text(
        json.dumps(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "token_name": "user-1",
                "created": "2026-08-20T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    config = compile_mapping(
        {
            "benchmark": {
                "seed": 1,
                "fact_store": {"database": str(tmp_path / "facts.sqlite")},
            },
            "activations": [
                {
                    "name": "corpus",
                    "plugin": "openai-messages-dataset",
                    "config": {"path": str(tmp_path / "requests.jsonl")},
                },
                {"name": "select", "plugin": "selection"},
                {
                    "name": "load",
                    "plugin": "fixed-concurrency",
                    "config": {
                        "concurrency": 1,
                        "measured_candidates_count": 1,
                        "warmup": {"kind": "disabled"},
                    },
                },
                {
                    "name": "api",
                    "plugin": "openai-chat",
                    "config": {
                        "base_url": "http://127.0.0.1:9",
                        "model": "m",
                        "stream": False,
                    },
                },
                {
                    "name": "html-first",
                    "plugin": "html-exporter",
                    "config": {"output": str(tmp_path / "a.html")},
                },
                {
                    "name": "csv-second",
                    "plugin": "csv-exporter",
                    "config": {"output": str(tmp_path / "b.csv")},
                },
                {
                    "name": "xlsx-third",
                    "plugin": "xlsx-exporter",
                    "config": {"output": str(tmp_path / "c.xlsx")},
                },
            ],
        }
    )
    assert [item.kind for item in config.results.exporters] == ["html", "csv", "xlsx"]
    profile = resolve_profile_binding(config.dataset.profile, config.dataset.profile_settings)
    snapshot = create_run_snapshot(
        config,
        profile_binding=profile,
        input_kind=profile.definition.capabilities.input_kinds[0],
    )
    delivery_names = [
        item["name"]
        for item in snapshot.plugin_set
        if item["plugin"] in {"html-exporter", "csv-exporter", "xlsx-exporter"}
    ]
    assert delivery_names == ["html-first", "csv-second", "xlsx-third"]
