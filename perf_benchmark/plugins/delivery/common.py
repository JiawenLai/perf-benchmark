"""Shared factory support for official Delivery Plugins."""

from perf_benchmark.plugin_catalog import PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class DeliveryPluginFactory:
    def __call__(self, config, _context: DefinitionCompileContext):
        return config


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
