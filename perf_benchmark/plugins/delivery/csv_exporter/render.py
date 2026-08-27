"""CSV layout owned by the csv-exporter Delivery Plugin."""

from __future__ import annotations

import csv
from pathlib import Path

from perf_benchmark.results.reports import (
    COMPARISON_STATISTICS_COLUMNS,
    STATISTICS_COLUMNS,
    ComparisonReport,
    ReportQueryService,
    comparison_statistic_rows,
)


def render_csv(service: ReportQueryService, trial_id: str, output: Path) -> None:
    trial = service.load_trial(trial_id)
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        if trial.run_status == "interrupted":
            writer.writerow(
                (
                    "AUDIT ONLY",
                    "interrupted experiment; incomplete results are not valid performance conclusions",
                )
            )
            writer.writerow(())
        writer.writerow(STATISTICS_COLUMNS)
        writer.writerows(service.statistics_rows(trial_id))


def render_comparison_csv(report: ComparisonReport, output: Path, _title: str | None) -> None:
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COMPARISON_STATISTICS_COLUMNS)
        writer.writerows(comparison_statistic_rows(report))


__all__ = ["render_comparison_csv", "render_csv"]
