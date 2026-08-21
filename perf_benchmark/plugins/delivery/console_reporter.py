"""Console Reporter Delivery Plugin."""

from perf_benchmark.config.models import ConsoleReporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor


class ConsoleReporterFactory(DeliveryPluginFactory):
    pass


class ConsoleReporterConfig(ConsoleReporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/console-reporter",
    ConsoleReporterConfig,
    "reporter",
    ConsoleReporterFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
