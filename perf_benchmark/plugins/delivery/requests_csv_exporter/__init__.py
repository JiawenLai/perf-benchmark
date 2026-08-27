"""Requests CSV Exporter Delivery Plugin."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.plugins.delivery.requests_csv_exporter.render import render_requests_csv


class RequestsCsvExporterFactory(DeliveryPluginFactory):
    pass


class RequestsCsvExporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: Path


DESCRIPTOR = delivery_descriptor(
    "requests-csv-exporter",
    RequestsCsvExporterConfig,
    "exporter",
    RequestsCsvExporterFactory(trial_renderer=render_requests_csv),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
