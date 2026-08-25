"""Shared factory support for Delivery Plugins."""

from perf_benchmark.plugin_catalog import PluginDescriptor
from perf_benchmark.plugin_contracts import ExporterDefinition
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class DeliveryPluginFactory:
    def __init__(self, *, trial_renderer=None, comparison_renderer=None):
        self._trial_renderer = trial_renderer
        self._comparison_renderer = comparison_renderer

    def __call__(self, config, _context: DefinitionCompileContext):
        if self._trial_renderer is None:
            return config
        return ExporterDefinition(self._trial_renderer, self._comparison_renderer)


def delivery_descriptor(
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


__all__ = ["DeliveryPluginFactory", "delivery_descriptor"]
