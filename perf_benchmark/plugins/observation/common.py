"""Shared factory support for observation Catalog Plugins."""

from perf_benchmark.plugins.observation.contract import ObservationPlugin
from perf_benchmark.plugins.host.catalog import PluginDescriptor


ObservationPluginFactory = ObservationPlugin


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


__all__ = ["ObservationPlugin", "ObservationPluginFactory", "observation_descriptor"]
