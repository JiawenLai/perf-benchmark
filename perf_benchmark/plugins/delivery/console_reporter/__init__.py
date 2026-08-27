"""Console Reporter Delivery Plugin."""

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.plugins.delivery.console_reporter.render import print_console_report


class ConsoleReporterFactory(DeliveryPluginFactory):
    pass


class ConsoleReporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


DESCRIPTOR = delivery_descriptor(
    "console-reporter",
    ConsoleReporterConfig,
    "reporter",
    ConsoleReporterFactory(renderer=print_console_report),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
