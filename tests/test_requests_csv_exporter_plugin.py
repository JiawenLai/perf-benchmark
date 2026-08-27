"""requests-csv-exporter Plugin owns request CSV layout (TDD seam)."""

from __future__ import annotations

import inspect
from pathlib import Path

from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.contracts import DefinitionCompileContext, ExporterDefinition


def test_requests_csv_exporter_renderer_lives_in_plugin_package(tmp_path: Path) -> None:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    activation = catalog.activate(
        {
            "name": "requests-csv",
            "plugin": "requests-csv-exporter",
            "config": {"output": str(tmp_path / "unused.csv")},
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
        "perf_benchmark.plugins.delivery.requests_csv_exporter"
    )
