"""Requests CSV Exporter Delivery Plugin."""

from perf_benchmark.config.models import RequestsCsvExporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor


class RequestsCsvExporterFactory(DeliveryPluginFactory):
    pass


class RequestsCsvExporterConfig(RequestsCsvExporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/requests-csv-exporter",
    RequestsCsvExporterConfig,
    "exporter",
    RequestsCsvExporterFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
