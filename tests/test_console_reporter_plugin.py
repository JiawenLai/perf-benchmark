"""console-reporter Plugin owns console layout (TDD seam)."""

from __future__ import annotations

import inspect
from pathlib import Path

from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.contracts import DefinitionCompileContext, ReporterDefinition


def test_console_reporter_renderer_lives_in_plugin_package() -> None:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    activation = catalog.activate(
        {"name": "console", "plugin": "console-reporter", "config": {}},
        expected_scope="execution",
    )
    provider = catalog.create_provider(
        activation, "reporter", DefinitionCompileContext(Path("facts.sqlite"))
    )
    assert isinstance(provider, ReporterDefinition)
    module = inspect.getmodule(provider.renderer)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.delivery.console_reporter"
    )
