"""HTML Exporter Delivery Plugin."""

from perf_benchmark.config.models import HtmlExporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor


class HtmlExporterFactory(DeliveryPluginFactory):
    pass


class HtmlExporterConfig(HtmlExporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/html-exporter",
    HtmlExporterConfig,
    "exporter",
    HtmlExporterFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
