from pathlib import Path

import pytest

from perf_benchmark.config.models import (
    CsvExporterPluginConfig,
    MySqlResultSinkPluginConfig,
)
from perf_benchmark.plugin_catalog import IndependentPluginCatalog
from perf_benchmark.plugins import register
from perf_benchmark.plugins.contracts import DefinitionCompileContext


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


@pytest.mark.parametrize(
    ("plugin", "contract", "config"),
    [
        ("builtin/console-reporter", "reporter", {}),
        ("builtin/html-exporter", "exporter", {"output": "report.html"}),
        ("builtin/csv-exporter", "exporter", {"output": "report.csv"}),
        (
            "builtin/requests-csv-exporter",
            "exporter",
            {"output": "requests.csv"},
        ),
        ("builtin/xlsx-exporter", "exporter", {"output": "report.xlsx"}),
        ("builtin/mysql-result-sink", "result-sink", {}),
    ],
)
def test_delivery_plugins_have_executable_factories(
    tmp_path: Path, plugin: str, contract: str, config: dict[str, object]
) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {"name": plugin.rsplit("/", 1)[-1], "plugin": plugin, "config": config},
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, contract, DefinitionCompileContext(tmp_path / "facts.sqlite")
    )

    if plugin == "builtin/csv-exporter":
        assert isinstance(provider, CsvExporterPluginConfig)
        assert provider.output == Path("report.csv")
    elif plugin == "builtin/mysql-result-sink":
        assert isinstance(provider, MySqlResultSinkPluginConfig)
    else:
        assert provider.kind in {"console", "html", "requests-csv", "xlsx"}


def test_delivery_activation_is_strict() -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        catalog.activate(
            {
                "name": "reporter",
                "plugin": "builtin/console-reporter",
                "config": {"unknown": True},
            },
            expected_scope="run",
        )
