"""Official post-run delivery Plugins."""

from __future__ import annotations

from perf_benchmark.config.models import (
    ConsoleReporterPluginConfig,
    CsvExporterPluginConfig,
    HtmlExporterPluginConfig,
    MySqlResultSinkPluginConfig,
    RequestsCsvExporterPluginConfig,
    XlsxExporterPluginConfig,
)
from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext


def _factory(model_type: type):
    def create(config, _context: DefinitionCompileContext):
        return model_type.model_validate(config)

    return create


def _descriptor(plugin: str, model_type: type, contract: str) -> PluginDescriptor:
    return PluginDescriptor(
        plugin=plugin,
        version="1",
        scope="run",
        config_schema=model_type,
        provides=(contract,),
        factory=_factory(model_type),
        source=__name__,
    )


DESCRIPTORS = (
    _descriptor("builtin/console-reporter", ConsoleReporterPluginConfig, "reporter"),
    _descriptor("builtin/html-exporter", HtmlExporterPluginConfig, "exporter"),
    _descriptor("builtin/csv-exporter", CsvExporterPluginConfig, "exporter"),
    _descriptor(
        "builtin/requests-csv-exporter", RequestsCsvExporterPluginConfig, "exporter"
    ),
    _descriptor("builtin/xlsx-exporter", XlsxExporterPluginConfig, "exporter"),
    _descriptor("builtin/mysql-result-sink", MySqlResultSinkPluginConfig, "result-sink"),
)


def register(catalog: IndependentPluginCatalog) -> None:
    for descriptor in DESCRIPTORS:
        catalog.register(descriptor)


__all__ = ["DESCRIPTORS", "register"]
