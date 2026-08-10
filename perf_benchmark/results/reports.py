from __future__ import annotations

import csv
import html
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple

from perf_benchmark.core.models import MetricName
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.results.formulas import persisted_metric_values
from perf_benchmark.results.metric_points import load_summary_from_metric_points
from perf_benchmark.results.report_facts import read_report_facts
from perf_benchmark.results.evidence import comparison_metric_row, iter_sweep_point_evidence
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.run_status import audit_notice, run_ids_in_database_order, validate_run_ids
from perf_benchmark.results.comparison import (
    MetricView,
    QualityLimitResult,
    percent_changes,
    resolve_metrics,
    quality_limit_results,
)


MAX_COMPARISON_TRIALS = 65_536
MAX_COMPARISON_BYTES = 64 * 1024 * 1024


REQUEST_COLUMNS = (
    "request_id",
    "attempt_id",
    "source_request_id",
    "session_id",
    "turn_id",
    "phase",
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
        "WHERE trial_id=? AND phase != 'warmup' AND outcome='success' "
        "AND prompt_tokens IS NOT NULL",
    ),
    (
        "output_tokens",
        "Output tokens",
        "tokens",
        "SELECT completion_tokens AS value FROM request_results "
        "WHERE trial_id=? AND phase != 'warmup' AND outcome='success' "
        "AND completion_tokens IS NOT NULL",
    ),
    (
        "session_turns",
        "Completed turns per session",
        "turns",
        "SELECT turns_completed AS value FROM session_results "
        "WHERE trial_id=? AND phase != 'warmup' AND outcome='success'",
    ),
    *(
        (
            metric,
            label,
            unit,
            None,
        )
        for metric, label, unit in (
            (MetricName.TTFT_MS, "Time to first token", "ms"),
            (MetricName.E2E_MS, "End-to-end latency", "ms"),
            (MetricName.TPOT_MS, "Time per output token", "ms/token"),
            (MetricName.ITL_MS, "Inter-token latency", "ms"),
            (MetricName.PREFILL_THROUGHPUT, "Prefill throughput", "tokens/s"),
            (MetricName.DECODE_THROUGHPUT, "Decode throughput", "tokens/s"),
            (MetricName.SESSION_DURATION_MS, "Session duration", "ms"),
        )
    ),
)


EXPORTERS = PluginRegistry("exporter")


ExporterDefinition = NamedTuple(
    "ExporterDefinition", [("trial_renderer", object), ("comparison_renderer", object)]
)
HistogramBin = NamedTuple("HistogramBin", [("lower", float), ("upper", float), ("count", int)])
MetricHistogram = NamedTuple(
    "MetricHistogram",
    [("metric", str), ("label", str), ("unit", str), ("count", int),
     ("bins", tuple[HistogramBin, ...])],
)
ComparisonCell = NamedTuple(
    "ComparisonCell",
    [("trial_id", str), ("model", str), ("metrics", Mapping[str, float | None])],
)
ComparisonRow = NamedTuple(
    "ComparisonRow",
    [("workload_kind", str), ("workload_config", Mapping[str, Any]),
     ("cells", tuple[ComparisonCell | None, ...]),
     ("changes", tuple[Mapping[str, float | None], ...])],
)


@dataclass(frozen=True, slots=True)
class ComparisonReport:
    run_ids: tuple[str, ...]
    metrics: tuple[MetricView, ...]
    rows: tuple[ComparisonRow, ...]
    quality_limits: tuple[QualityLimitResult, ...]
    trial_details: tuple[tuple[str, str, Mapping[str, Any]], ...] = ()
    point_evidence: Iterable[tuple[object, ...]] = ()
    run_statuses: Mapping[str, str] = field(default_factory=dict)


TrialReport = NamedTuple(
    "TrialReport",
    [("run_id", str), ("trial_id", str), ("status", str), ("run_status", str),
     ("workload_kind", str),
     ("workload_config", Mapping[str, Any]), ("effective_config", Mapping[str, Any]),
     ("run_facts", Mapping[str, Any]), ("trial_facts", Mapping[str, Any]),
     ("scheduling", tuple[Mapping[str, Any], ...]), ("summary", Mapping[str, Any]),
     ("diagnostics", Mapping[str, Any]), ("distributions", tuple[MetricHistogram, ...])],
)


class _ComparisonPointEvidence:
    def __init__(self, database, run_ids, trial_by_id):
        self.database = database
        self.run_ids = tuple(run_ids)
        self.trial_by_id = trial_by_id

    def __iter__(self):
        return _iter_comparison_point_rows(self.database, self.run_ids, self.trial_by_id)


def _iter_comparison_point_rows(database, run_ids, trial_by_id):
    selected = set(run_ids)
    for evidence in iter_sweep_point_evidence(database):
        run_id, kind, config_json = trial_by_id.get(
            evidence.anchor_trial_id, (None, None, None)
        )
        if run_id not in selected:
            continue
        for item in evidence.metrics:
            yield (run_id, evidence.point_id, kind, config_json, *comparison_metric_row(item))


class ReportQueryService:
    def __init__(
        self,
        database: str | Path,
        *,
        fetch_batch_size: int = 1000,
        xlsx_sheet_rows: int = 1_048_576,
        histogram_bins: int = 24,
    ) -> None:
        for valid, message in (
            (fetch_batch_size > 0, "fetch_batch_size must be positive"),
            (1 < xlsx_sheet_rows <= 1_048_576, "xlsx_sheet_rows must be between 2 and 1048576"),
            (1 <= histogram_bins <= 200, "histogram_bins must be between 1 and 200"),
        ):
            if not valid:
                raise ValueError(message)
        (
            self.database,
            self.fetch_batch_size,
            self.xlsx_sheet_rows,
            self.histogram_bins,
        ) = (Path(database), fetch_batch_size, xlsx_sheet_rows, histogram_bins)
        self.max_rows_buffered = 0

    def export(
        self,
        trial_id: str,
        format: str,
        output: str | Path,
        plugin=None,
        *,
        include_interrupted: bool = False,
    ) -> Path:
        trial = self.load_trial(trial_id)
        validate_run_ids(
            self.database, (trial.run_id,), include_interrupted=include_interrupted
        )
        definition = plugin.factory if plugin is not None else EXPORTERS.resolve(format).factory
        renderer = definition.trial_renderer
        with _atomic_output(output) as (destination, temporary):
            renderer(self, trial_id, temporary)
        return destination

    def export_comparison(
        self,
        run_ids: tuple[str, ...],
        format: str,
        output: str | Path,
        *,
        metrics: tuple[str, ...] = (),
        metric_stats: tuple[str, ...] = (),
        lower_metrics: tuple[str, ...] = (),
        quality_limits: tuple[float, float] | None = None,
        title: str | None = None,
        plugin=None,
        include_interrupted: bool = False,
    ) -> Path:
        report = self.build_comparison(
            run_ids,
            metrics=metrics,
            metric_stats=metric_stats,
            lower_metrics=lower_metrics,
            quality_limits=quality_limits,
            include_interrupted=include_interrupted,
        )
        definition = plugin.factory if plugin is not None else EXPORTERS.resolve(format).factory
        renderer = definition.comparison_renderer
        with _atomic_output(output) as (destination, temporary):
            renderer(report, temporary, title)
        return destination

    def build_comparison(
        self,
        run_ids: tuple[str, ...],
        *,
        metrics: tuple[str, ...] = (),
        metric_stats: tuple[str, ...] = (),
        lower_metrics: tuple[str, ...] = (),
        quality_limits: tuple[float, float] | None = None,
        include_interrupted: bool = False,
    ) -> ComparisonReport:
        if not run_ids or len(set(run_ids)) != len(run_ids):
            raise ValueError("comparison requires unique run IDs")
        statuses = validate_run_ids(
            self.database, run_ids, include_interrupted=include_interrupted
        )
        metric_views = resolve_metrics(metrics, metric_stats, lower_metrics)
        placeholders = ",".join("?" for _ in run_ids)
        run_positions = {run_id: index for index, run_id in enumerate(run_ids)}
        aligned: dict[tuple[str, str], list[ComparisonCell | None]] = {}
        configs: dict[tuple[str, str], Mapping[str, Any]] = {}
        with self._connect() as connection:
            trial_count, comparison_bytes = connection.execute(
                f"SELECT COUNT(*), COALESCE(SUM("
                "length(COALESCE(t.trial_id, '')) + length(COALESCE(t.run_id, '')) + "
                "length(COALESCE(t.workload_kind, '')) + "
                "length(COALESCE(t.workload_config_json, '')) + "
                "COALESCE((SELECT SUM(length(COALESCE(scope_id, '')) + "
                "length(COALESCE(window, '')) + length(COALESCE(metric, '')) + "
                "length(COALESCE(statistic, '')) + length(COALESCE(unit, '')) + "
                "length(COALESCE(unavailable_reason, '')) + 96) FROM metric_points "
                "WHERE metric_points.trial_id=t.trial_id), 0)), 0) "
                f"FROM trials t WHERE t.run_id IN ({placeholders}) AND t.status='completed'",
                run_ids,
            ).fetchone()
            if trial_count > MAX_COMPARISON_TRIALS:
                raise ValueError(
                    "comparison exceeds its bounded Trial envelope: "
                    f"trials={trial_count}/{MAX_COMPARISON_TRIALS}"
                )
            if comparison_bytes > MAX_COMPARISON_BYTES:
                raise ValueError(
                    "comparison exceeds its bounded fact envelope: "
                    f"bytes={comparison_bytes}/{MAX_COMPARISON_BYTES}"
                )
            run_rows = connection.execute(
                f"SELECT run_id, effective_config_json FROM runs WHERE run_id IN ({placeholders})",
                run_ids,
            ).fetchall()
            all_trial_rows = connection.execute(
                f"SELECT run_id, trial_id, workload_kind, workload_config_json "
                f"FROM trials WHERE run_id IN ({placeholders}) AND status='completed'",
                run_ids,
            ).fetchall()
            run_configs = {run_id: _object(config) for run_id, config in run_rows}
            models = {
                run_id: str(config.get("target", {}).get("model") or run_id)
                for run_id, config in run_configs.items()
            }
            trial_summaries = {
                trial_id: load_summary_from_metric_points(connection, trial_id)
                for _run_id, trial_id, _kind, _config in all_trial_rows
            }
            trial_by_id = {
                trial_id: (run_id, kind, config_json)
                for run_id, trial_id, kind, config_json in all_trial_rows
            }
            point_count = 0
            for evidence in iter_sweep_point_evidence(self.database, batch_size=self.fetch_batch_size):
                run_id, kind, config_json = trial_by_id.get(
                    evidence.anchor_trial_id, (None, None, None)
                )
                if run_id not in run_ids:
                    continue
                point_count += 1
                summary = {}
                for item in evidence.metrics:
                    if item.availability != "available" or item.statistic_kind != "median":
                        continue
                    source = item.statistic_source
                    if source == "value":
                        summary[item.metric] = item.value
                    else:
                        summary.setdefault(item.metric, {})[source] = item.value
                config = _object(config_json)
                config_key = json.dumps(config, sort_keys=True, separators=(",", ":"))
                key = (kind, config_key)
                cells = aligned.setdefault(key, [None] * len(run_ids))
                if cells[run_positions[run_id]] is not None:
                    raise ValueError(f"duplicate comparison scenario in run {run_id}: {key}")
                cells[run_positions[run_id]] = ComparisonCell(
                    evidence.point_id,
                    models[run_id],
                    {
                        name: _nested_number(summary, path)
                        for name, _label, path, _direction in metric_views
                    },
                )
                configs[key] = config
        summaries = trial_summaries
        trial_rows = () if point_count else all_trial_rows
        point_evidence = ()
        if point_count:
            point_evidence = _ComparisonPointEvidence(self.database, run_ids, trial_by_id)
        missing = [run_id for run_id in run_ids if run_id not in run_configs]
        if missing:
            raise KeyError(f"runs not found: {', '.join(missing)}")
        for run_id, trial_id, kind, config_json in trial_rows:
            config = _object(config_json)
            config_key = json.dumps(config, sort_keys=True, separators=(",", ":"))
            key = (kind, config_key)
            cells = aligned.setdefault(key, [None] * len(run_ids))
            if cells[run_positions[run_id]] is not None:
                raise ValueError(f"duplicate comparison scenario in run {run_id}: {key}")
            summary = summaries[trial_id]
            cells[run_positions[run_id]] = ComparisonCell(
                trial_id,
                models[run_id],
                {
                    name: _nested_number(summary, path)
                    for name, _label, path, _direction in metric_views
                },
            )
            configs[key] = config
        rows = tuple(
            ComparisonRow(
                key[0],
                configs[key],
                tuple(aligned[key]),
                percent_changes(aligned[key], metric_views),
            )
            for key in sorted(aligned)
        )
        return ComparisonReport(
            run_ids,
            metric_views,
            rows,
            quality_limit_results(rows, run_ids, metric_views, quality_limits),
            tuple(
                (run_id, trial_id, trial_summaries[trial_id])
                for run_id, trial_id, _kind, _config in all_trial_rows
            ),
            point_evidence,
            statuses,
        )

    def run_ids(self, *, include_interrupted: bool = False) -> set[str]:
        return set(run_ids_in_database_order(self.database, include_interrupted=include_interrupted))

    def run_ids_in_database_order(self, *, include_interrupted: bool = False) -> tuple[str, ...]:
        return run_ids_in_database_order(self.database, include_interrupted=include_interrupted)

    def request_rows(self, trial_id: str, phase: str | None = None):
        self.max_rows_buffered = 0
        clause, params = (" AND phase=?", (trial_id, phase)) if phase else ("", (trial_id,))
        with self._connect() as connection:
            cursor = connection.execute(
                f"SELECT {', '.join(REQUEST_COLUMNS)} FROM request_results "
                f"WHERE trial_id=?{clause} ORDER BY request_id",
                params,
            )
            while rows := cursor.fetchmany(self.fetch_batch_size):
                self.max_rows_buffered = max(self.max_rows_buffered, len(rows))
                yield from rows

    def load_trial(self, trial_id: str) -> TrialReport:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT t.run_id, t.trial_id, t.status, r.status, t.workload_kind,
                       t.workload_config_json, t.diagnostics_json,
                       r.effective_config_json
                FROM trials t
                JOIN runs r ON r.run_id = t.run_id
                WHERE t.trial_id = ?
                """,
                (trial_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"trial not found: {trial_id}")
            facts = read_report_facts(connection, row[0], trial_id)
            summary = load_summary_from_metric_points(connection, trial_id)
            itl_lists = any(
                row[1] == "itl_ns_json"
                for row in connection.execute("PRAGMA table_info(request_results)")
            )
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
                        *(
                            persisted_metric_values(metric, trial_id, itl_lists=itl_lists)
                            if isinstance(metric, MetricName)
                            else (query, (trial_id,))
                        ),
                        bin_limit=self.histogram_bins,
                    )
                ).count
            )
        return TrialReport(
            run_id=row[0],
            trial_id=row[1],
            status=row[2],
            run_status=row[3],
            workload_kind=row[4],
            workload_config=_object(row[5]),
            summary=summary,
            diagnostics=_object(row[6]),
            effective_config=_object(row[7]),
            run_facts=facts.run,
            trial_facts=facts.trial,
            scheduling=facts.scheduling,
            distributions=distributions,
        )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(f"file:{self.database.resolve()}?mode=ro", uri=True)


ReportService = ReportQueryService


def _object(value: str | None) -> Mapping[str, Any]:
    parsed = json.loads(value) if value else {}
    if not isinstance(parsed, dict):
        raise ValueError("report JSON value must be an object")
    return parsed


@contextmanager
def _atomic_output(output: str | Path):
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(f"{destination.suffix}.tmp")
    try:
        yield destination, temporary
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def _render_comparison_csv(report: ComparisonReport, output: Path) -> None:
    metric_names = tuple(name for name, _label, _path, _direction in report.metrics)
    change_names = tuple(f"{name}_pct_change" for name in metric_names)
    quality_limits = {item.run_id: item for item in report.quality_limits}
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            ("workload_kind", "workload_config", "run_id", "run_status", "model", "trial_id")
            + metric_names
            + change_names
            + (("ttft_limit_ms", "decode_min_tokens_per_second", "max_acceptable_concurrency") if quality_limits else ())
        )
        for row in report.rows:
            config = json.dumps(row.workload_config, sort_keys=True, separators=(",", ":"))
            for index, (run_id, cell) in enumerate(zip(report.run_ids, row.cells)):
                writer.writerow(
                    (
                        row.workload_kind,
                        config,
                        run_id,
                        report.run_statuses.get(run_id, ""),
                        cell.model if cell else "",
                        cell.trial_id if cell else "",
                    )
                    + tuple(cell.metrics[name] if cell else "" for name in metric_names)
                    + tuple(row.changes[index].get(name, "") for name in metric_names)
                    + (
                        (
                            quality_limits[run_id].ttft_limit_ms,
                            quality_limits[run_id].decode_min,
                            quality_limits[run_id].maximum_acceptable_concurrency,
                        )
                        if quality_limits
                        else ()
                    )
                )


def _render_csv(service: ReportQueryService, trial_id: str, output: Path) -> None:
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
        writer.writerow(REQUEST_COLUMNS)
        writer.writerows(service.request_rows(trial_id))


def _render_xlsx(service: ReportQueryService, trial_id: str, output: Path) -> None:
    try:
        import openpyxl
    except ImportError as error:
        raise RuntimeError("XLSX export requires the datasets extra") from error
    workbook = openpyxl.Workbook(write_only=True)
    trial = service.load_trial(trial_id)
    if trial.run_status == "interrupted":
        audit = workbook.create_sheet("AUDIT-ONLY")
        audit.append(("Run status", "interrupted"))
        audit.append(
            ("Warning", "Incomplete results must not be used for performance conclusions")
        )
    sheet_index = 1
    sheet = workbook.create_sheet(f"requests-{sheet_index}")
    sheet.append(REQUEST_COLUMNS)
    rows_on_sheet = 1
    for row in service.request_rows(trial_id):
        if rows_on_sheet >= service.xlsx_sheet_rows:
            sheet_index += 1
            sheet = workbook.create_sheet(f"requests-{sheet_index}")
            sheet.append(REQUEST_COLUMNS)
            rows_on_sheet = 1
        sheet.append(row)
        rows_on_sheet += 1
    workbook.save(output)


def _render_html(service: ReportQueryService, trial_id: str, output: Path) -> None:
    output.write_text(render_trial_html(service.load_trial(trial_id)), encoding="utf-8")


def _render_comparison_csv_plugin(
    report: ComparisonReport, output: Path, _title: str | None
) -> None:
    _render_comparison_csv(report, output)


def _render_comparison_xlsx_plugin(
    report: ComparisonReport, output: Path, _title: str | None
) -> None:
    from perf_benchmark.results.report_xlsx import export_comparison_xlsx

    export_comparison_xlsx(report, output)


def _render_comparison_html_plugin(
    report: ComparisonReport, output: Path, title: str | None
) -> None:
    with output.open("w", encoding="utf-8") as stream:
        stream.writelines(_comparison_html_chunks(report, title))


def _histogram(
    connection: sqlite3.Connection,
    trial_id: str,
    metric: str | MetricName,
    label: str,
    unit: str,
    query: str,
    params: tuple[object, ...],
    bin_limit: int,
) -> MetricHistogram:
    count, minimum, maximum = connection.execute(
        f"SELECT COUNT(*), MIN(value), MAX(value) FROM ({query})", params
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
            (*params, maximum, bin_limit - 1, minimum, bin_limit, maximum, minimum),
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
    return MetricHistogram(
        metric.value if isinstance(metric, MetricName) else metric, label, unit, count, bins
    )


def _nested_number(value: Mapping[str, Any], path: tuple[str, ...]) -> float | None:
    current: Any = value
    for key in path:
        if not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]
    return float(current) if isinstance(current, (int, float)) else None


def _comparison_html_chunks(report: ComparisonReport, title: str | None = None):
    title = title or "Benchmark comparison"
    metric_headers = "".join(
        f'<th data-direction="{direction}">{html.escape(label)}</th><th>{html.escape(name)} change %</th>'
        for name, label, _path, direction in report.metrics
    )
    yield f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
body {{ margin:0; padding:30px; font:13px/1.45 system-ui,sans-serif; color:#243447; background:#f3f6f9; }}
h1 {{ margin:0; color:#0d47a1; font-size:24px; }} .subtitle {{ margin:6px 0 20px; color:#667085; }}
.table-wrap {{ overflow:auto; border:1px solid #dfe5ec; border-radius:10px; background:#fff; box-shadow:0 2px 9px #24364b12; }}
table {{ width:100%; border-collapse:separate; border-spacing:0; }}
th,td {{ padding:9px 10px; border-right:1px solid #e5eaf0; border-bottom:1px solid #e5eaf0; text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }}
th {{ position:sticky; top:0; z-index:1; color:#fff; background:#1565c0; }}
th:first-child,td:first-child,th:nth-child(2),td:nth-child(2),th:nth-child(3),td:nth-child(3),th:nth-child(4),td:nth-child(4),th:nth-child(5),td:nth-child(5) {{ text-align:left; }}
tbody tr:nth-child(even) {{ background:#f8fafc; }} code {{ max-width:320px; display:inline-block; overflow:hidden; text-overflow:ellipsis; font-size:11px; vertical-align:bottom; }}
.change.good {{ color:#1b5e20; background:#e8f5e9; }} .change.bad {{ color:#b71c1c; background:#ffebee; }}
.audit {{ margin:16px 0; padding:12px; color:#8a1c1c; background:#ffebee; border:1px solid #ef9a9a; font-weight:700; }}
</style></head><body><h1>{html.escape(title)}</h1><p class="subtitle">{len(report.run_ids)} runs - {len(report.rows)} workload scenarios - change is relative to the first run</p>
{audit_notice(report.run_ids, report.run_statuses)}<div class="table-wrap"><table><thead><tr><th>Workload</th><th>Configuration</th><th>Run</th><th>Run status</th><th>Model</th><th>Trial</th>
{metric_headers}</tr></thead><tbody>"""
    for row in report.rows:
        config = html.escape(json.dumps(row.workload_config, sort_keys=True))
        for index, (run_id, cell) in enumerate(zip(report.run_ids, row.cells)):
            metrics = "".join(
                f"<td>{html.escape(str(cell.metrics[name])) if cell else ''}</td>"
                f'<td class="change" data-direction="{direction}">{html.escape(str(row.changes[index].get(name, "")))}</td>'
                for name, _label, _path, direction in report.metrics
            )
            yield (
                f"<tr><td>{html.escape(row.workload_kind)}</td><td><code>{config}</code></td>"
                f"<td>{html.escape(run_id)}</td><td>{html.escape(report.run_statuses.get(run_id, ''))}</td>"
                f"<td>{html.escape(cell.model) if cell else ''}</td>"
                f"<td>{html.escape(cell.trial_id) if cell else ''}</td>{metrics}</tr>"
            )
    yield "</tbody></table></div>"
    if report.point_evidence:
        yield (
            "<h2>Sweep Point robust evidence</h2><table><thead><tr>"
            "<th>Run</th><th>Point</th><th>Metric</th><th>Statistic</th><th>Value</th>"
            "<th>Availability</th><th>Valid/expected</th><th>Missing</th><th>Reason</th>"
            "</tr></thead><tbody>"
        )
        for row in report.point_evidence:
            yield "<tr>" + "".join(
                f"<td>{html.escape(str(value if value is not None else '—'))}</td>"
                for value in (
                    row[0], row[1], row[4], row[5], row[6], row[7],
                    f"{row[9] or 0}/{row[10] or 0}", row[11], row[8],
                )
            ) + "</tr>"
        yield "</tbody></table>"
    if report.trial_details:
        yield (
            "<h2>Individual Trial evidence</h2><table><thead><tr><th>Run</th><th>Trial</th>"
            "<th>Request throughput</th><th>Succeeded</th></tr></thead>"
            "<tbody>"
        )
        for run_id, trial_id, summary in report.trial_details:
            yield (
                f"<tr><td>{html.escape(run_id)}</td><td>{html.escape(trial_id)}</td>"
                f"<td>{html.escape(str(summary.get('request_throughput', '—')))}</td>"
                f"<td>{html.escape(str(summary.get('succeeded', '—')))}</td></tr>"
            )
        yield "</tbody></table>"
    if report.quality_limits:
        yield "<h2>Quality-limit maximum concurrency</h2><table>"
        for item in report.quality_limits:
            yield (
                f"<tr><td>{html.escape(item.run_id)}</td>"
                f"<td>TTFT &le; {item.ttft_limit_ms:g} ms; "
                f"decode &ge; {item.decode_min:g} tokens/s</td>"
                f"<td>{item.maximum_acceptable_concurrency:g}</td></tr>"
            )
        yield "</table>"
    yield """<script>
document.querySelectorAll('td.change').forEach(c=>{const v=parseFloat(c.textContent);if(Number.isNaN(v))return;const good=c.dataset.direction==='lower'?v<=0:v>=0;c.classList.add(good?'good':'bad');c.textContent=(v>0?'+':'')+v.toFixed(2)+'%';});
</script></body></html>"""


EXPORTERS.register("csv", ExporterDefinition(_render_csv, _render_comparison_csv_plugin))
EXPORTERS.register("xlsx", ExporterDefinition(_render_xlsx, _render_comparison_xlsx_plugin))
EXPORTERS.register("html", ExporterDefinition(_render_html, _render_comparison_html_plugin))


def exporter_bindings(
    formats: tuple[str, ...], *, comparison: bool = False
) -> tuple[PluginBinding, ...]:
    return tuple(
        EXPORTERS.binding(name, config={"comparison": comparison}, order=order)
        for order, name in enumerate(formats)
    )


def configured_exporter_bindings(configured) -> tuple[PluginBinding, ...]:
    return tuple(
        EXPORTERS.binding(
            item.kind,
            config=item.model_dump(mode="json", exclude={"kind"}),
            order=order,
            criticality="post-run",
        )
        for order, item in enumerate(configured)
    )
