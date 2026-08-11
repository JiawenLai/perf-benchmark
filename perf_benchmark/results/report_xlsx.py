from __future__ import annotations

from pathlib import Path

from perf_benchmark.results.reports import (
    COMPARISON_STATISTICS_COLUMNS,
    ComparisonReport,
    comparison_statistic_rows,
)


def export_comparison_xlsx(report: ComparisonReport, output: Path) -> None:
    try:
        import openpyxl
    except ImportError as error:
        raise RuntimeError("XLSX export requires the datasets extra") from error
    workbook = openpyxl.Workbook(write_only=True)
    sheets = {
        "sweep-point": workbook.create_sheet("point_summary"),
        "trial": workbook.create_sheet("trial_statistics"),
    }
    for sheet in sheets.values():
        sheet.append(COMPARISON_STATISTICS_COLUMNS)
    for row in comparison_statistic_rows(report):
        sheets[row.scope].append(row)
    workbook.save(output)
