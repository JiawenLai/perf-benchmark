"""Console Reporter Delivery Plugin."""

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.contract import DeliveryPlugin
from perf_benchmark.plugins.delivery.console_reporter.render import print_console_report


class ConsoleReporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ConsoleReporterPlugin(DeliveryPlugin):
    plugin = "console-reporter"
    config_model = ConsoleReporterConfig
    provides = ("reporter",)
    renderer = staticmethod(print_console_report)


PLUGIN = ConsoleReporterPlugin()
SPEC = PLUGIN.spec()
ConsoleReporterFactory = ConsoleReporterPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
