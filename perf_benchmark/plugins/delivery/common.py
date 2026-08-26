"""Shared factory support for Delivery Plugins."""

from perf_benchmark.plugins.catalog import PluginDescriptor
from perf_benchmark.plugins.contracts import ExporterDefinition, ReporterDefinition, SinkDefinition
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class DeliveryPluginFactory:
    def __init__(
        self, *, trial_renderer=None, comparison_renderer=None, renderer=None, builder=None
    ):
        self._trial_renderer = trial_renderer
        self._comparison_renderer = comparison_renderer
        self._renderer = renderer
        self._builder = builder

    def __call__(self, config, _context: DefinitionCompileContext):
        if self._builder is not None:
            return SinkDefinition(self._builder)
        if self._renderer is not None:
            return ReporterDefinition(self._renderer)
        if self._trial_renderer is not None:
            return ExporterDefinition(self._trial_renderer, self._comparison_renderer)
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
