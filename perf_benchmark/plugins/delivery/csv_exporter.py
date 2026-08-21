"""CSV Exporter Delivery Plugin."""

from perf_benchmark.config.models import CsvExporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor


class CsvExporterFactory(DeliveryPluginFactory):
    pass


class CsvExporterConfig(CsvExporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/csv-exporter",
    CsvExporterConfig,
    "exporter",
    CsvExporterFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
