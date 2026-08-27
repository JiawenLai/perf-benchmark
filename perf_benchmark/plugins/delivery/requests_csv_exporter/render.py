"""Requests CSV layout owned by the requests-csv-exporter Delivery Plugin."""

from __future__ import annotations

import csv
from pathlib import Path

from perf_benchmark.results.reports import REQUEST_COLUMNS, ReportQueryService


def render_requests_csv(service: ReportQueryService, trial_id: str, output: Path) -> None:
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(REQUEST_COLUMNS)
        writer.writerows(service.request_rows(trial_id))


__all__ = ["render_requests_csv"]
