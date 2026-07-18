from __future__ import annotations

import csv
import html
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


REQUEST_COLUMNS = (
    "request_id",
    "source_request_id",
    "session_id",
    "turn_id",
    "outcome",
    "scheduled_ns",
    "started_ns",
    "first_output_ns",
    "completed_ns",
    "prompt_tokens",
    "completion_tokens",
    "cached_tokens",
    "http_status",
    "error_code",
    "error_message",
)

DISTRIBUTION_SOURCES = (
    (
        "input_tokens",
        "Input tokens",
        "tokens",
        "SELECT prompt_tokens AS value FROM request_results "
        "WHERE trial_id=? AND outcome='success' AND prompt_tokens IS NOT NULL",
    ),
    (
        "output_tokens",
        "Output tokens",
        "tokens",
        "SELECT completion_tokens AS value FROM request_results "
        "WHERE trial_id=? AND outcome='success' AND completion_tokens IS NOT NULL",
    ),
    (
        "session_turns",
        "Completed turns per session",
        "turns",
        "SELECT turns_completed AS value FROM session_results "
        "WHERE trial_id=? AND outcome='success'",
    ),
    *(
        (
            metric,
            label,
            unit,
            "SELECT value FROM metric_samples WHERE trial_id=? AND metric="
            f"'{metric}'",
        )
        for metric, label, unit in (
            ("ttft_ms", "Time to first token", "ms"),
            ("e2e_ms", "End-to-end latency", "ms"),
            ("tpot_ms", "Time per output token", "ms/token"),
            ("itl_ms", "Inter-token latency", "ms"),
            ("decode_throughput", "Decode throughput", "tokens/s"),
            ("session_duration_ms", "Session duration", "ms"),
        )
    ),
)


@dataclass(frozen=True, slots=True)
class HistogramBin:
    lower: float
    upper: float
    count: int


@dataclass(frozen=True, slots=True)
class MetricHistogram:
    metric: str
    label: str
    unit: str
    count: int
    bins: tuple[HistogramBin, ...]


@dataclass(frozen=True, slots=True)
class TrialReport:
    run_id: str
    trial_id: str
    status: str
    workload_kind: str
    workload_config: Mapping[str, Any]
    effective_config: Mapping[str, Any]
    manifest: Mapping[str, Any]
    summary: Mapping[str, Any]
    distributions: tuple[MetricHistogram, ...]


class ReportService:
    def __init__(
        self,
        database: str | Path,
        *,
        fetch_batch_size: int = 1000,
        xlsx_sheet_rows: int = 1_048_576,
        histogram_bins: int = 24,
    ) -> None:
        if fetch_batch_size <= 0:
            raise ValueError("fetch_batch_size must be positive")
        if not 1 < xlsx_sheet_rows <= 1_048_576:
            raise ValueError("xlsx_sheet_rows must be between 2 and 1048576")
        if not 1 <= histogram_bins <= 200:
            raise ValueError("histogram_bins must be between 1 and 200")
        self.database = Path(database)
        self.fetch_batch_size = fetch_batch_size
        self.xlsx_sheet_rows = xlsx_sheet_rows
        self.histogram_bins = histogram_bins
        self.max_rows_buffered = 0

    def export(self, trial_id: str, format: str, output: str | Path) -> Path:
        destination = Path(output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(f"{destination.suffix}.tmp")
        try:
            if format == "csv":
                self._export_csv(trial_id, temporary)
            elif format == "xlsx":
                self._export_xlsx(trial_id, temporary)
            elif format == "html":
                self._export_html(self._load_trial(trial_id), temporary)
            else:
                raise ValueError(f"unsupported report format: {format!r}")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
        return destination

    def _export_csv(self, trial_id: str, output: Path) -> None:
        self.max_rows_buffered = 0
        with self._connect() as connection, output.open(
            "w", encoding="utf-8", newline=""
        ) as stream:
            cursor = connection.execute(
                f"SELECT {', '.join(REQUEST_COLUMNS)} FROM request_results "
                "WHERE trial_id=? ORDER BY request_id",
                (trial_id,),
            )
            writer = csv.writer(stream)
            writer.writerow(REQUEST_COLUMNS)
            while rows := cursor.fetchmany(self.fetch_batch_size):
                self.max_rows_buffered = max(self.max_rows_buffered, len(rows))
                writer.writerows(rows)

    def _export_xlsx(self, trial_id: str, output: Path) -> None:
        try:
            import openpyxl
        except ImportError as error:
            raise RuntimeError("XLSX export requires the datasets extra") from error
        self.max_rows_buffered = 0
        workbook = openpyxl.Workbook(write_only=True)
        sheet_index = 1
        sheet = workbook.create_sheet(f"requests-{sheet_index}")
        sheet.append(REQUEST_COLUMNS)
        rows_on_sheet = 1
        with self._connect() as connection:
            cursor = connection.execute(
                f"SELECT {', '.join(REQUEST_COLUMNS)} FROM request_results "
                "WHERE trial_id=? ORDER BY request_id",
                (trial_id,),
            )
            while rows := cursor.fetchmany(self.fetch_batch_size):
                self.max_rows_buffered = max(self.max_rows_buffered, len(rows))
                for row in rows:
                    if rows_on_sheet >= self.xlsx_sheet_rows:
                        sheet_index += 1
                        sheet = workbook.create_sheet(f"requests-{sheet_index}")
                        sheet.append(REQUEST_COLUMNS)
                        rows_on_sheet = 1
                    sheet.append(row)
                    rows_on_sheet += 1
        workbook.save(output)

    def _load_trial(self, trial_id: str) -> TrialReport:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT t.run_id, t.trial_id, t.status, t.workload_kind,
                       t.workload_config_json, t.summary_json,
                       r.effective_config_json, r.manifest_json
                FROM trials t
                JOIN runs r ON r.run_id = t.run_id
                WHERE t.trial_id = ?
                """,
                (trial_id,),
            ).fetchone()
            distributions = tuple(
                histogram
                for metric, label, unit, query in DISTRIBUTION_SOURCES
                if (
                    histogram := _histogram(
                        connection,
                        trial_id,
                        metric,
                        label,
                        unit,
                        query,
                        self.histogram_bins,
                    )
                ).count
            )
        if row is None:
            raise KeyError(f"trial not found: {trial_id}")
        return TrialReport(
            run_id=row[0],
            trial_id=row[1],
            status=row[2],
            workload_kind=row[3],
            workload_config=_object(row[4]),
            summary=_object(row[5]),
            effective_config=_object(row[6]),
            manifest=_object(row[7]),
            distributions=distributions,
        )

    def _export_html(self, report: TrialReport, output: Path) -> None:
        summary_rows = "".join(
            f"<tr><th>{html.escape(str(key))}</th><td>{_display(value)}</td></tr>"
            for key, value in report.summary.items()
        )
        config_json = html.escape(
            json.dumps(report.effective_config, ensure_ascii=False, indent=2)
        )
        manifest_json = html.escape(
            json.dumps(report.manifest, ensure_ascii=False, indent=2)
        )
        distributions = "".join(_render_histogram(item) for item in report.distributions)
        document = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Benchmark report {html.escape(report.trial_id)}</title>
<style>
body {{ margin: 0; font: 14px/1.5 system-ui, sans-serif; color: #202124; background: #f7f8fa; }}
main {{ max-width: 1040px; margin: 0 auto; padding: 32px 20px 56px; }}
h1 {{ margin: 0 0 6px; font-size: 24px; letter-spacing: 0; }}
h2 {{ margin: 30px 0 10px; font-size: 17px; letter-spacing: 0; }}
.meta {{ color: #5f6368; }}
table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #dfe1e5; }}
th, td {{ padding: 9px 12px; border-bottom: 1px solid #e8eaed; text-align: left; vertical-align: top; }}
th {{ width: 32%; font-weight: 600; background: #f8f9fa; }}
pre {{ overflow: auto; padding: 14px; border: 1px solid #dfe1e5; background: #fff; font-size: 12px; }}
.distributions {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; }}
.histogram {{ border: 1px solid #dfe1e5; background: #fff; padding: 14px; }}
.histogram h3 {{ margin: 0 0 10px; font-size: 14px; }}
.histogram-bin {{ display: grid; grid-template-columns: 105px 1fr 52px; gap: 8px; align-items: center; margin: 4px 0; font-size: 11px; }}
.histogram-range {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #5f6368; }}
.histogram-track {{ height: 8px; background: #edf0f2; }}
.histogram-fill {{ display: block; height: 100%; background: #167d6d; }}
.histogram-count {{ text-align: right; font-variant-numeric: tabular-nums; }}
</style>
</head>
<body><main>
<h1>Benchmark report</h1>
<div class="meta">Run {html.escape(report.run_id)} &middot; Trial {html.escape(report.trial_id)} &middot; {html.escape(report.status)}</div>
<h2>Workload</h2>
<table><tr><th>Kind</th><td>{html.escape(report.workload_kind)}</td></tr></table>
<h2>Summary</h2><table>{summary_rows}</table>
<h2>Distributions</h2><div class="distributions">{distributions}</div>
<h2>Effective config</h2><pre>{config_json}</pre>
<h2>Run manifest</h2><pre>{manifest_json}</pre>
</main></body></html>"""
        output.write_text(document, encoding="utf-8")

    def _connect(self) -> sqlite3.Connection:
        uri = f"file:{self.database.resolve()}?mode=ro"
        return sqlite3.connect(uri, uri=True)


def _object(value: str | None) -> Mapping[str, Any]:
    if not value:
        return {}
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("report JSON value must be an object")
    return parsed


def _display(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return f"<code>{html.escape(json.dumps(value, ensure_ascii=False))}</code>"
    return html.escape(str(value))


def _histogram(
    connection: sqlite3.Connection,
    trial_id: str,
    metric: str,
    label: str,
    unit: str,
    query: str,
    bin_limit: int,
) -> MetricHistogram:
    count, minimum, maximum = connection.execute(
        f"SELECT COUNT(*), MIN(value), MAX(value) FROM ({query})", (trial_id,)
    ).fetchone()
    if not count:
        return MetricHistogram(metric, label, unit, 0, ())
    minimum = float(minimum)
    maximum = float(maximum)
    if minimum == maximum:
        bins = (HistogramBin(minimum, maximum, count),)
    else:
        rows = connection.execute(
            f"""
            WITH samples(value) AS ({query}),
            bucketed(bucket) AS (
              SELECT CASE WHEN value >= ? THEN ?
                          ELSE CAST((value - ?) * ? / (? - ?) AS INTEGER) END
              FROM samples
            )
            SELECT bucket, COUNT(*) FROM bucketed GROUP BY bucket ORDER BY bucket
            """,
            (trial_id, maximum, bin_limit - 1, minimum, bin_limit, maximum, minimum),
        ).fetchall()
        width = (maximum - minimum) / bin_limit
        bins = tuple(
            HistogramBin(
                minimum + index * width,
                maximum if index == bin_limit - 1 else minimum + (index + 1) * width,
                bucket_count,
            )
            for index, bucket_count in rows
        )
    return MetricHistogram(metric, label, unit, count, bins)


def _render_histogram(histogram: MetricHistogram) -> str:
    maximum_count = max(item.count for item in histogram.bins)
    rows = "".join(
        '<div class="histogram-bin">'
        f'<span class="histogram-range" title="{_range(item, histogram.unit)}">'
        f"{_range(item, histogram.unit)}</span>"
        '<span class="histogram-track">'
        f'<span class="histogram-fill" style="width:{item.count / maximum_count * 100:.2f}%"></span>'
        "</span>"
        f'<span class="histogram-count">{item.count}</span></div>'
        for item in histogram.bins
    )
    return (
        f'<section class="histogram" data-metric="{html.escape(histogram.metric)}">'
        f"<h3>{html.escape(histogram.label)} ({histogram.count})</h3>{rows}</section>"
    )


def _range(item: HistogramBin, unit: str) -> str:
    if item.lower == item.upper:
        value = f"{item.lower:.3g}"
    else:
        value = f"{item.lower:.3g}-{item.upper:.3g}"
    return html.escape(f"{value} {unit}")
