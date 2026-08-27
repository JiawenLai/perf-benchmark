"""Shared factory support for observation Catalog Plugins."""

from perf_benchmark.plugins.catalog import PluginDescriptor
from perf_benchmark.plugins.contracts import AnalyzerDefinition, DefinitionCompileContext
from perf_benchmark.plugins.contracts import TelemetryDefinition


class ObservationPluginFactory:
    def __init__(self, *, sink=None, analyze=None):
        self._sink = sink
        self._analyze = analyze

    def __call__(self, config, _context: DefinitionCompileContext):
        if self._sink is not None:
            return TelemetryDefinition(build_sink=lambda: self._sink(config))
        if self._analyze is not None:
            return AnalyzerDefinition(analyze=lambda *args, **kwargs: self._analyze(config, *args, **kwargs))
        return config


def observation_descriptor(
    plugin: str, config_schema: type, contract: str, factory: object, source: str
) -> PluginDescriptor:
    return PluginDescriptor(
        plugin=plugin,
        version="1",
        scope="execution",
        config_schema=config_schema,
        provides=(contract,),
        factory=factory,
        source=source,
    )


__all__ = ["ObservationPluginFactory", "observation_descriptor"]
