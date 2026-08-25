from pathlib import Path

import pytest

from perf_benchmark.config.models import MySqlResultSinkPluginConfig
from perf_benchmark.plugin_contracts import ExporterDefinition, ReporterDefinition
from perf_benchmark.plugin_catalog import IndependentPluginCatalog
from perf_benchmark.plugins import register
from perf_benchmark.plugins.contracts import DefinitionCompileContext


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


DELIVERY_CASES = [
    ("builtin/console-reporter", "reporter", {}),
    ("builtin/html-exporter", "exporter", {"output": "report.html"}),
    ("builtin/csv-exporter", "exporter", {"output": "report.csv"}),
    ("builtin/requests-csv-exporter", "exporter", {"output": "requests.csv"}),
    ("builtin/xlsx-exporter", "exporter", {"output": "report.xlsx"}),
    ("builtin/mysql-result-sink", "result-sink", {}),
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
        assert isinstance(provider, MySqlResultSinkPluginConfig)
    else:
        raise AssertionError(f"unexpected contract {contract!r}")
    source_module = (
        f"perf_benchmark.plugins.delivery.{plugin.removeprefix('builtin/').replace('-', '_')}"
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
                "plugin": "builtin/console-reporter",
                "config": {"unknown": True},
            },
            expected_scope="execution",
        )
