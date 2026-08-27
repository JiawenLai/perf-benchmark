"""html-exporter Plugin owns HTML layout (TDD seam)."""

from __future__ import annotations

import inspect
from pathlib import Path

from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.contracts import DefinitionCompileContext, ExporterDefinition
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.reports import ReportQueryService
from result_facts_support import STEADY_POLICY, run_facts, trial_facts
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase
import sqlite3


def test_html_exporter_renderer_lives_in_plugin_package(tmp_path: Path) -> None:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    activation = catalog.activate(
        {
            "name": "html",
            "plugin": "html-exporter",
            "config": {"output": str(tmp_path / "unused.html")},
        },
        expected_scope="execution",
    )
    provider = catalog.create_provider(
        activation, "exporter", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert isinstance(provider, ExporterDefinition)
    module = inspect.getmodule(provider.trial_renderer)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.delivery.html_exporter"
    )


def test_html_exporter_writes_trial_html_with_run_id(tmp_path: Path) -> None:
    from perf_benchmark.plugins.delivery.html_exporter.render import render_html

    database = ResultDatabase(tmp_path / "results.db")
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run(
        "run-a",
        effective_config={"target": {"model": "m"}},
        run_facts=run_facts(route={"platform": "test", "tool_version": "html"}),
    )
    ingestion.begin_trial(
        "run-a-trial-0001",
        "run-a",
        workload_kind="fixed-concurrency",
        config={"concurrency": 1},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="sel"),
    )
    with sqlite3.connect(tmp_path / "results.db") as connection:
        connection.execute(
            "UPDATE runs SET status='completed', completed_at=CURRENT_TIMESTAMP WHERE run_id='run-a'"
        )
        connection.execute(
            "UPDATE trials SET status='completed', completed_at=CURRENT_TIMESTAMP "
            "WHERE trial_id='run-a-trial-0001'"
        )
    output = tmp_path / "trial.html"
    render_html(ReportQueryService(tmp_path / "results.db"), "run-a-trial-0001", output)
    text = output.read_text(encoding="utf-8")
    assert "run-a" in text
    assert "run-a-trial-0001" in text
    # Independent check: same service load path used by Chassis HTML helper.
    assert "run-a" in render_trial_html(
        ReportQueryService(tmp_path / "results.db").load_trial("run-a-trial-0001")
    )
