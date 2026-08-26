"""Console Reporter Delivery Plugin."""

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.results.reporting.console import print_console_report


class ConsoleReporterFactory(DeliveryPluginFactory):
    pass


class ConsoleReporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


DESCRIPTOR = delivery_descriptor(
    "builtin/console-reporter",
    ConsoleReporterConfig,
    "reporter",
    ConsoleReporterFactory(renderer=print_console_report),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
