"""Requests CSV Exporter Delivery Plugin."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.contract import DeliveryPlugin
from perf_benchmark.plugins.delivery.requests_csv_exporter.render import render_requests_csv


class RequestsCsvExporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: Path


class RequestsCsvExporterPlugin(DeliveryPlugin):
    plugin = "requests-csv-exporter"
    config_schema = RequestsCsvExporterConfig
    provides = ("exporter",)
    trial_renderer = staticmethod(render_requests_csv)


PLUGIN = RequestsCsvExporterPlugin()
DESCRIPTOR = PLUGIN.descriptor()
RequestsCsvExporterFactory = RequestsCsvExporterPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
