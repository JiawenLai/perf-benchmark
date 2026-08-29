"""Shared factory support for observation Catalog Plugins."""

from perf_benchmark.plugins.observation.contract import ObservationPlugin
from perf_benchmark.plugins.host.registry import PluginSpec


ObservationPluginFactory = ObservationPlugin


def observation_descriptor(
    plugin: str, config_model: type, contract: str, factory: object, source: str
) -> PluginSpec:
    return PluginSpec(
        name=plugin,
        kind=contract,
        version="1",
        config_model=config_model,
        factory=factory,
        source=source,
    )


__all__ = ["ObservationPlugin", "ObservationPluginFactory", "observation_descriptor"]
