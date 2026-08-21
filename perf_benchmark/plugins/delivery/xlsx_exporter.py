"""XLSX Exporter Delivery Plugin."""

from perf_benchmark.config.models import XlsxExporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor


class XlsxExporterFactory(DeliveryPluginFactory):
    pass


class XlsxExporterConfig(XlsxExporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/xlsx-exporter",
    XlsxExporterConfig,
    "exporter",
    XlsxExporterFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
