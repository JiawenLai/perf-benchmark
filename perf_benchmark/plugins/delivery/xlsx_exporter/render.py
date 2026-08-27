"""XLSX layout owned by the xlsx-exporter Delivery Plugin."""

from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.results.reports import (
    REQUEST_COLUMNS,
    STATISTICS_COLUMNS,
    ComparisonReport,
    ReportQueryService,
)


def render_xlsx(service: ReportQueryService, trial_id: str, output: Path) -> None:
    try:
        import openpyxl
    except ImportError as error:
        raise RuntimeError("XLSX export requires the datasets extra") from error
    workbook = openpyxl.Workbook(write_only=True)
    trial = service.load_trial(trial_id)
    if trial.run_status == "interrupted":
        audit = workbook.create_sheet("AUDIT-ONLY")
        audit.append(("Run status", "interrupted"))
        audit.append(("Warning", "Incomplete results must not be used for performance conclusions"))
    statistics = workbook.create_sheet("metric_statistics")
    statistics.append(STATISTICS_COLUMNS)
    for row in service.statistics_rows(trial_id):
        statistics.append(row)
    metadata = workbook.create_sheet("metadata")
    metadata.append(("field", "value"))
    metadata.append(("run_id", trial.run_id))
    metadata.append(("trial_id", trial.trial_id))
    metadata.append(("workload_kind", trial.workload_kind))
    metadata.append(("workload_config", json.dumps(trial.workload_config, sort_keys=True)))
    sheet_index = 1
    sheet = workbook.create_sheet("request_details")
    sheet.append(REQUEST_COLUMNS)
    rows_on_sheet = 1
    for row in service.request_rows(trial_id):
        if rows_on_sheet >= service.xlsx_sheet_rows:
            sheet_index += 1
            sheet = workbook.create_sheet(f"request_details_{sheet_index}")
            sheet.append(REQUEST_COLUMNS)
            rows_on_sheet = 1
        sheet.append(row)
        rows_on_sheet += 1
    workbook.save(output)


def render_comparison_xlsx(report: ComparisonReport, output: Path, _title: str | None) -> None:
    from perf_benchmark.results.report_xlsx import export_comparison_xlsx

    export_comparison_xlsx(report, output)


__all__ = ["render_comparison_xlsx", "render_xlsx"]
