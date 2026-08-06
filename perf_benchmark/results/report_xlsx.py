from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.results.reports import ComparisonReport


def export_comparison_xlsx(report: ComparisonReport, output: Path) -> None:
    try:
        import openpyxl
    except ImportError as error:
        raise RuntimeError("XLSX export requires the datasets extra") from error
    workbook = openpyxl.Workbook(write_only=True)
    sheet = workbook.create_sheet("comparison")
    names = tuple(name for name, _label, _path, _direction in report.metrics)
    changes = tuple(f"{name}_pct_change" for name in names)
    sheet.append(
        ("workload_kind", "workload_config", "run_id", "run_status", "model", "trial_id")
        + names
        + changes
    )
    for row in report.rows:
        config = json.dumps(row.workload_config, sort_keys=True, separators=(",", ":"))
        for index, (run_id, cell) in enumerate(zip(report.run_ids, row.cells)):
            sheet.append(
                (
                    row.workload_kind,
                    config,
                    run_id,
                    report.run_statuses.get(run_id, ""),
                    cell.model if cell else "",
                    cell.trial_id if cell else "",
                )
                + tuple(cell.metrics[name] if cell else "" for name in names)
                + tuple(row.changes[index].get(name, "") for name in names)
            )
    if report.quality_limits:
        sheet = workbook.create_sheet("quality-limits")
        sheet.append(("run_id", "ttft_limit_ms", "decode_min_tokens_per_second", "max_acceptable_concurrency"))
        for result in report.quality_limits:
            sheet.append(
                (result.run_id, result.ttft_limit_ms, result.decode_min, result.max_concurrency)
            )
    workbook.save(output)
