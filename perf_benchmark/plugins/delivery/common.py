"""Shared factory support for Delivery Plugins."""

from perf_benchmark.plugins.delivery.contract import DeliveryPlugin
from perf_benchmark.plugins.host.registry import PluginSpec


DeliveryPluginFactory = DeliveryPlugin


def delivery_descriptor(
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


__all__ = ["DeliveryPlugin", "DeliveryPluginFactory", "delivery_descriptor"]
