"""Shared factory support for Delivery Plugins."""

from perf_benchmark.plugins.delivery.contract import DeliveryPlugin
from perf_benchmark.plugins.host.catalog import PluginDescriptor


DeliveryPluginFactory = DeliveryPlugin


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


__all__ = ["DeliveryPlugin", "DeliveryPluginFactory", "delivery_descriptor"]
