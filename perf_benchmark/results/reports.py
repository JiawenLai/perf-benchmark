from __future__ import annotations

import csv
import html
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple

from perf_benchmark.plugins.catalog import PluginActivation, frozen_catalog
from perf_benchmark.plugins.contracts import ExporterDefinition
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.metric_points import load_summary_from_metric_points
from perf_benchmark.results.report_facts import read_report_facts
from perf_benchmark.results.evidence import SUPPORTED_SWEEP_POINT_FORMULA_VERSIONS
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.run_status import (
    audit_notice,
    run_ids_in_database_order,
    validate_run_ids,
)


MAX_COMPARISON_TRIALS = 65_536
MAX_COMPARISON_BYTES = 64 * 1024 * 1024


def exporter_formats() -> tuple[str, ...]:
    return tuple(
        sorted(
            item["plugin"].rsplit("/", 1)[-1].removesuffix("-exporter")
            for item in frozen_catalog().installed()
            if "exporter" in item["provides"]
        )
    )




def exporter_definitions() -> dict[str, PluginActivation]:
    catalog = frozen_catalog()
    result = {}
    for item in catalog.installed():
        if "exporter" not in item["provides"]:
            continue
        plugin = item["plugin"]
        kind = plugin.rsplit("/", 1)[-1].removesuffix("-exporter")
        activation = catalog.activate(
            {"name": kind, "plugin": plugin, "config": {"output": "unused"}},
            expected_scope="execution",
        )
        result[kind] = activation
    return result


def _default_exporter_binding(format: str) -> PluginActivation:
    return exporter_bindings((format,))[0]

REQUEST_COLUMNS = (
    "logical_request_id",
    "logical_outcome",
    "terminal_attempt_id",
    "attempt_id",
    "attempt_outcome",
    "source_request_id",
    "session_id",
    "turn_id",
    "phase",
    "offered_ns",
    "logical_completed_ns",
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
STATISTICS_COLUMNS = (
    "trial_id",
    "window",
    "start_ns",
    "end_ns",
    "duration_ns",
    "metric",
    "statistic",
    "value",
    "unit",
    "availability",
    "unavailable_reason",
)
ComparisonStatistic = NamedTuple(
    "ComparisonStatistic",
    [
        ("run_id", str),
        ("run_status", str),
        ("model", str),
        ("trial_id", str),
        ("workload_kind", str),
        ("workload_config", str),
        ("scope", str),
        ("scope_id", str),
        ("window", str),
        ("metric", str),
        ("statistic", str),
        ("value", float | None),
        ("unit", str),
        ("availability", str),
        ("unavailable_reason", str | None),
        ("repetition_index", int),
        ("baseline_trial_id", str | None),
        ("baseline_scope_id", str | None),
        ("baseline_value", float | None),
        ("baseline_availability", str | None),
    ],
)
ComparisonExportRow = NamedTuple(
    "ComparisonExportRow",
    [
        ("workload_kind", str),
        ("workload_config", str),
        ("run_id", str),
        ("run_status", str),
        ("model", str),
        ("trial_id", str),
        ("scope", str),
        ("scope_id", str),
        ("window", str),
        ("metric", str),
        ("statistic", str),
        ("value", float | None),
        ("unit", str),
        ("availability", str),
        ("unavailable_reason", str | None),
        ("baseline_run_id", str),
        ("baseline_trial_id", str | None),
        ("baseline_scope_id", str | None),
        ("pct_change_from_baseline", float | None),
        ("pct_change_availability", str),
        ("pct_change_unavailable_reason", str | None),
    ],
)
COMPARISON_STATISTICS_COLUMNS = ComparisonExportRow._fields


@dataclass(frozen=True, slots=True)
class ComparisonReport:
    run_ids: tuple[str, ...]
    run_statuses: Mapping[str, str]
    statistics: Iterable[ComparisonStatistic]


TrialReport = NamedTuple(
    "TrialReport",
    [
        ("run_id", str),
        ("trial_id", str),
        ("status", str),
        ("run_status", str),
        ("workload_kind", str),
        ("workload_config", Mapping[str, Any]),
        ("effective_config", Mapping[str, Any]),
        ("run_facts", Mapping[str, Any]),
        ("trial_facts", Mapping[str, Any]),
        ("scheduling", tuple[Mapping[str, Any], ...]),
        ("summary", Mapping[str, Any]),
        ("diagnostics", Mapping[str, Any]),
    ],
)


class _ComparisonStatistics:
    def __init__(self, service, run_ids, run_statuses, models):
        self.service = service
        self.run_ids = tuple(run_ids)
        self.run_statuses = run_statuses
        self.models = models

    def __iter__(self):
        yield from self.service._comparison_statistics(self.run_ids, self.run_statuses, self.models)


class ReportQueryService:
    def __init__(
        self,
        database: str | Path,
        *,
        fetch_batch_size: int = 1000,
        xlsx_sheet_rows: int = 1_048_576,
    ) -> None:
        for valid, message in (
            (fetch_batch_size > 0, "fetch_batch_size must be positive"),
            (1 < xlsx_sheet_rows <= 1_048_576, "xlsx_sheet_rows must be between 2 and 1048576"),
        ):
            if not valid:
                raise ValueError(message)
        (
            self.database,
            self.fetch_batch_size,
            self.xlsx_sheet_rows,
        ) = (Path(database), fetch_batch_size, xlsx_sheet_rows)
        self.max_rows_buffered = 0

    def export(
        self,
        trial_id: str,
        format: str,
        output: str | Path,
        plugin: PluginActivation | None = None,
        *,
        include_interrupted: bool = False,
    ) -> Path:
        trial = self.load_trial(trial_id)
        validate_run_ids(self.database, (trial.run_id,), include_interrupted=include_interrupted)
        plugin = _default_exporter_binding(format) if plugin is None else plugin
        definition = _exporter_definition(plugin)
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
        title: str | None = None,
        plugin: PluginActivation | None = None,
        include_interrupted: bool = False,
    ) -> Path:
        report = self.build_comparison(
            run_ids,
            include_interrupted=include_interrupted,
        )
        plugin = _default_exporter_binding(format) if plugin is None else plugin
        definition = _exporter_definition(plugin)
        renderer = definition.comparison_renderer
        with _atomic_output(output) as (destination, temporary):
            renderer(report, temporary, title)
        return destination

    def build_comparison(
        self,
        run_ids: tuple[str, ...],
        *,
        include_interrupted: bool = False,
    ) -> ComparisonReport:
        if not run_ids or len(set(run_ids)) != len(run_ids):
            raise ValueError("comparison requires unique run IDs")
        statuses = validate_run_ids(self.database, run_ids, include_interrupted=include_interrupted)
        placeholders = ",".join("?" for _ in run_ids)
        with self._connect() as connection:
            trial_count, comparison_bytes = connection.execute(
                f"SELECT COUNT(*), COALESCE(SUM("
                "length(COALESCE(t.trial_id, '')) + length(COALESCE(t.run_id, '')) + "
                "length(COALESCE(t.workload_kind, '')) + "
                "length(COALESCE(t.workload_config_json, '')) + "
                "length(COALESCE(t.projection_policy_json, '')) + "
                "COALESCE((SELECT SUM(length(COALESCE(scope_id, '')) + "
                "length(COALESCE(window, '')) + length(COALESCE(metric, '')) + "
                "length(COALESCE(statistic, '')) + length(COALESCE(unit, '')) + "
                "length(COALESCE(unavailable_reason, '')) + 96) FROM metric_points "
                "WHERE metric_points.trial_id=t.trial_id), 0)), 0) "
                f"FROM trials t WHERE t.run_id IN ({placeholders}) AND t.status='completed'",
                run_ids,
            ).fetchone()
            run_config_bytes = connection.execute(
                f"SELECT COALESCE(SUM(length(effective_config_json)), 0) FROM runs "
                f"WHERE run_id IN ({placeholders})",
                run_ids,
            ).fetchone()[0]
            comparison_bytes += run_config_bytes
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
            run_cursor = connection.execute(
                f"SELECT run_id, effective_config_json FROM runs WHERE run_id IN ({placeholders})",
                run_ids,
            )
            run_configs = {}
            while run_rows := run_cursor.fetchmany(self.fetch_batch_size):
                run_configs.update((run_id, _object(config)) for run_id, config in run_rows)
            missing = [run_id for run_id in run_ids if run_id not in run_configs]
            if missing:
                raise KeyError(f"runs not found: {', '.join(missing)}")
            models = {
                run_id: str(config.get("target", {}).get("model") or run_id)
                for run_id, config in run_configs.items()
            }
        return ComparisonReport(
            run_ids=run_ids,
            run_statuses=statuses,
            statistics=_ComparisonStatistics(self, run_ids, statuses, models),
        )

    def _comparison_statistics(self, run_ids, run_statuses, models):
        self.max_rows_buffered = 0
        placeholders = ",".join("?" for _ in run_ids)
        point_versions = tuple(sorted(SUPPORTED_SWEEP_POINT_FORMULA_VERSIONS))
        point_placeholders = ",".join("?" for _ in point_versions)
        run_order = " ".join(f"WHEN ? THEN {index}" for index, _run_id in enumerate(run_ids))
        query = f"""
            WITH baseline AS (
              SELECT bt.workload_kind, bt.workload_config_json,
                     COALESCE(json_extract(bt.projection_policy_json, '$.repetition_index'), 1)
                       AS repetition_index,
                     bp.scope, bp.window, bp.metric, bp.statistic, bp.unit,
                     bt.trial_id AS baseline_trial_id,
                     bp.scope_id AS baseline_scope_id,
                     bp.value AS baseline_value,
                     bp.availability AS baseline_availability
              FROM trials bt
              JOIN metric_points bp ON bp.trial_id=bt.trial_id
              WHERE bt.run_id=? AND bt.status='completed'
                AND ((bp.scope='trial' AND bp.formula_version=?) OR
                     (bp.scope='sweep-point'
                      AND bp.formula_version IN ({point_placeholders})))
            )
            SELECT t.run_id, t.trial_id, t.workload_kind, t.workload_config_json,
                   t.projection_policy_json, p.scope, p.scope_id, p.window, p.metric,
                   p.statistic, p.value, p.unit, p.availability, p.unavailable_reason,
                   b.baseline_trial_id, b.baseline_scope_id, b.baseline_value,
                   b.baseline_availability
            FROM trials t
            JOIN metric_points p ON p.trial_id=t.trial_id
            LEFT JOIN baseline b
              ON b.workload_kind=t.workload_kind
             AND b.workload_config_json=t.workload_config_json
             AND b.scope=p.scope AND b.window=p.window AND b.metric=p.metric
             AND b.statistic=p.statistic AND b.unit=p.unit
             AND (p.scope!='trial' OR b.repetition_index=COALESCE(
                   json_extract(t.projection_policy_json, '$.repetition_index'), 1))
            WHERE t.run_id IN ({placeholders}) AND t.status='completed'
              AND ((p.scope='trial' AND p.formula_version=?) OR
                   (p.scope='sweep-point'
                    AND p.formula_version IN ({point_placeholders})))
            ORDER BY p.scope, t.workload_kind, t.workload_config_json, p.window,
                     p.metric, p.statistic, p.unit,
                     CASE WHEN p.scope='trial' THEN COALESCE(
                       json_extract(t.projection_policy_json, '$.repetition_index'), 1)
                     ELSE 0 END,
                     CASE t.run_id {run_order} ELSE {len(run_ids)} END,
                     p.scope_id, t.trial_id
        """
        params = (
            run_ids[0],
            FORMULA_VERSION,
            *point_versions,
            *run_ids,
            FORMULA_VERSION,
            *point_versions,
            *run_ids,
        )
        previous_identity = None
        with self._connect() as connection:
            cursor = connection.execute(query, params)
            while rows := cursor.fetchmany(self.fetch_batch_size):
                self.max_rows_buffered = max(self.max_rows_buffered, len(rows))
                for row in rows:
                    (
                        run_id,
                        trial_id,
                        kind,
                        config,
                        policy_json,
                        scope,
                        scope_id,
                        window,
                        metric,
                        statistic,
                        value,
                        unit,
                        availability,
                        reason,
                        baseline_trial_id,
                        baseline_scope_id,
                        baseline_value,
                        baseline_availability,
                    ) = row
                    item = ComparisonStatistic(
                        run_id,
                        run_statuses[run_id],
                        models[run_id],
                        trial_id,
                        kind,
                        config,
                        scope,
                        scope_id,
                        window,
                        metric,
                        statistic,
                        value,
                        unit,
                        availability,
                        reason,
                        _comparison_repetition_index(policy_json),
                        baseline_trial_id,
                        baseline_scope_id,
                        baseline_value,
                        baseline_availability,
                    )
                    identity = (_comparison_statistic_key(item), run_id)
                    if identity == previous_identity:
                        raise ValueError(
                            f"duplicate comparison statistic for run {run_id}: {identity[0]}"
                        )
                    previous_identity = identity
                    yield item

    def run_ids(self, *, include_interrupted: bool = False) -> set[str]:
        return set(
            run_ids_in_database_order(self.database, include_interrupted=include_interrupted)
        )

    def run_ids_in_database_order(self, *, include_interrupted: bool = False) -> tuple[str, ...]:
        return run_ids_in_database_order(self.database, include_interrupted=include_interrupted)

    def request_rows(self, trial_id: str, phase: str | None = None):
        self.max_rows_buffered = 0
        clause = " AND logical.phase=?" if phase else ""
        params = (trial_id, phase) if phase else (trial_id,)
        with self._connect() as connection:
            cursor = connection.execute(
                "SELECT logical.request_id,logical.outcome,logical.terminal_attempt_id,"
                "attempt.attempt_id,attempt.outcome,logical.source_request_id,"
                "attempt.session_id,attempt.turn_id,logical.phase,logical.offered_ns,"
                "logical.completed_ns,attempt.scheduled_ns,attempt.started_ns,"
                "attempt.first_output_ns,attempt.completed_ns,attempt.prompt_tokens,"
                "attempt.completion_tokens,attempt.cached_tokens,attempt.http_status,"
                "attempt.error_code,attempt.error_message "
                "FROM logical_requests logical LEFT JOIN request_results attempt "
                "ON attempt.trial_id=logical.trial_id AND attempt.request_id=logical.request_id "
                f"WHERE logical.trial_id=?{clause} "
                "ORDER BY logical.request_id,attempt.attempt_id",
                params,
            )
            while rows := cursor.fetchmany(self.fetch_batch_size):
                self.max_rows_buffered = max(self.max_rows_buffered, len(rows))
                yield from rows

    def statistics_rows(self, trial_id: str):
        self.max_rows_buffered = 0
        window_order = (
            "CASE p.window WHEN 'overall' THEN 0 WHEN 'last30s' THEN 1 "
            "WHEN 'drop_first_20pct' THEN 2 WHEN 'steady' THEN 3 "
            "WHEN 'steady_core' THEN 4 ELSE 5 END"
        )
        with self._connect() as connection:
            cursor = connection.execute(
                "SELECT p.trial_id,p.window,w.start_ns,w.end_ns,w.duration_ns,"
                "p.metric,p.statistic,p.value,p.unit,p.availability,p.unavailable_reason "
                "FROM metric_points p LEFT JOIN trial_windows w ON w.trial_id=p.trial_id "
                "AND w.window=p.window AND w.formula_version=p.formula_version "
                f"WHERE p.trial_id=? AND p.scope='trial' AND p.formula_version=? "
                f"ORDER BY {window_order},p.metric,p.statistic",
                (trial_id, FORMULA_VERSION),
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
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COMPARISON_STATISTICS_COLUMNS)
        writer.writerows(comparison_statistic_rows(report))


def _comparison_statistic_key(item: ComparisonStatistic) -> tuple[str, ...]:
    key = (
        item.workload_kind,
        item.workload_config,
        item.scope,
        item.window,
        item.metric,
        item.statistic,
        item.unit,
    )
    return (*key, str(item.repetition_index)) if item.scope == "trial" else key


def comparison_statistic_rows(report: ComparisonReport):
    baseline_run = report.run_ids[0]
    for item in report.statistics:
        change, availability, reason = _comparison_percent_change(item)
        yield ComparisonExportRow(
            item.workload_kind,
            item.workload_config,
            item.run_id,
            item.run_status,
            item.model,
            item.trial_id,
            item.scope,
            item.scope_id,
            item.window,
            item.metric,
            item.statistic,
            item.value,
            item.unit,
            item.availability,
            item.unavailable_reason,
            baseline_run,
            item.baseline_trial_id,
            item.baseline_scope_id,
            change,
            availability,
            reason,
        )


def _comparison_percent_change(
    item: ComparisonStatistic,
) -> tuple[float | None, str, str | None]:
    if item.baseline_trial_id is None:
        return None, "unavailable", "missing_baseline"
    if item.baseline_availability != "available" or item.baseline_value is None:
        return None, "unavailable", "unavailable_baseline"
    if item.baseline_value == 0:
        return None, "unavailable", "zero_baseline"
    if item.availability != "available" or item.value is None:
        return None, "unavailable", "unavailable_value"
    return (item.value - item.baseline_value) / item.baseline_value * 100, "available", None


def _comparison_repetition_index(policy_json: str | None) -> int:
    policy = _object(policy_json)
    value = policy.get("repetition_index", 1)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError("comparison Trial repetition_index must be a positive integer")
    return value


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


def render_requests_csv(service: ReportQueryService, trial_id: str, output: Path) -> None:
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(REQUEST_COLUMNS)
        writer.writerows(service.request_rows(trial_id))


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


def render_html(service: ReportQueryService, trial_id: str, output: Path) -> None:
    output.write_text(render_trial_html(service.load_trial(trial_id)), encoding="utf-8")


def render_comparison_csv(report: ComparisonReport, output: Path, _title: str | None) -> None:
    _render_comparison_csv(report, output)


def render_comparison_xlsx(report: ComparisonReport, output: Path, _title: str | None) -> None:
    from perf_benchmark.results.report_xlsx import export_comparison_xlsx

    export_comparison_xlsx(report, output)


def render_comparison_html(report: ComparisonReport, output: Path, title: str | None) -> None:
    with output.open("w", encoding="utf-8") as stream:
        stream.writelines(_comparison_html_chunks(report, title))


def _comparison_html_chunks(report: ComparisonReport, title: str | None = None):
    yield from _comparison_statistics_html_chunks(report, title)


def _comparison_statistics_html_chunks(report: ComparisonReport, title: str | None = None):
    page_title = title or "Benchmark comparison"
    run_headers = "".join(f"<th>{html.escape(run_id)}</th>" for run_id in report.run_ids)
    yield f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(page_title)}</title>
<style>
body{{margin:0;padding:24px;color:#263238;background:#f4f6f8;font:13px/1.45 system-ui,sans-serif}}
h1{{margin:0 0 6px;color:#174a68;font-size:24px;letter-spacing:0}}p{{color:#667085}}
input{{width:min(420px,100%);margin:12px 0;padding:9px 11px;border:1px solid #aebbc6;border-radius:6px}}
.wrap{{overflow:auto;border:1px solid #dfe5ec;background:#fff}}
table{{width:100%;border-collapse:collapse}}th,td{{padding:8px 9px;border:1px solid #e5eaf0;white-space:nowrap;text-align:right}}
th{{position:sticky;top:0;color:#fff;background:#174a68}}th:nth-child(-n+7),td:nth-child(-n+7){{text-align:left}}
tbody tr:nth-child(even){{background:#f8fafc}}code{{font-size:11px}}.audit{{padding:10px;color:#8a1c1c;background:#ffebee}}
</style></head><body><h1>{html.escape(page_title)}</h1>
<p>{len(report.run_ids)} runs · first run is the comparison baseline · all metric points are shown</p>
{audit_notice(report.run_ids, report.run_statuses)}
    <input id="filter" type="search" placeholder="Filter workload, window, metric or statistic">"""
    scopes = (
        ("sweep-point", "Point Summary / Sweep Point robust evidence"),
        ("trial", "Trial Statistics"),
    )
    for selected_scope, heading in scopes:
        opened = False
        selected = (item for item in report.statistics if item.scope == selected_scope)
        for key, items in groupby(selected, key=_comparison_statistic_key):
            if not opened:
                opened = True
                yield (
                    f'<h2>{heading}</h2><div class="wrap"><table><thead><tr>'
                    f"<th>Workload</th><th>Configuration</th><th>Point / Trial</th>"
                    f"<th>Window</th><th>Metric</th><th>Statistic</th><th>Unit</th>"
                    f"{run_headers}</tr></thead><tbody>"
                )
            kind, config, _scope, window, metric, statistic, unit, *_identity = key
            values = {item.run_id: item for item in items}
            cells = "".join(
                f"<td>{'unavailable' if values.get(run_id) is None or values[run_id].value is None else html.escape(f'{values[run_id].value:.6g}')}</td>"
                for run_id in report.run_ids
            )
            identities = " / ".join(
                f"{run_id}: {item.scope_id if item.scope == 'sweep-point' else item.trial_id}"
                for run_id in report.run_ids
                if (item := values.get(run_id)) is not None
            )
            search = html.escape(" ".join((*key, identities)).casefold())
            yield (
                f'<tr data-search="{search}"><td>{html.escape(kind)}</td>'
                f"<td><code>{html.escape(config)}</code></td>"
                f"<td>{html.escape(identities)}</td><td>{html.escape(window)}</td>"
                f"<td>{html.escape(metric)}</td><td>{html.escape(statistic)}</td>"
                f"<td>{html.escape(unit)}</td>{cells}</tr>"
            )
        if opened:
            yield "</tbody></table></div>"
    yield """<script>
const input=document.getElementById('filter');input.addEventListener('input',()=>{const q=input.value.trim().toLowerCase();document.querySelectorAll('tbody tr[data-search]').forEach(row=>row.hidden=q&&!row.dataset.search.includes(q));});
</script></body></html>"""


def exporter_bindings(
    formats: tuple[str, ...], *, comparison: bool = False
) -> tuple[PluginActivation, ...]:
    installed = {
        item["plugin"]: item
        for item in frozen_catalog().installed()
        if "exporter" in item["provides"]
    }
    selected = tuple(
        item for item in installed.values()
        if item["plugin"].rsplit("/", 1)[-1].removesuffix("-exporter") in formats
    )
    if len(selected) != len(formats):
        raise ValueError(f"unknown exporter Plugin format(s): {formats!r}")
    return tuple(
        _activate_exporter(
            frozen_catalog().activate(
                {"name": name, "plugin": plugin, "config": {"output": "."}},
                expected_scope="execution",
            )
        )
        for name, plugin in zip(formats, (item["plugin"] for item in selected))
    )


def _activate_exporter(activation: PluginActivation) -> PluginActivation:
    provider = frozen_catalog().create_provider(activation, "exporter", None)
    return replace(activation, factory=provider)


def _exporter_definition(binding: PluginActivation) -> ExporterDefinition:
    if binding.category != "exporter" or not isinstance(binding.factory, ExporterDefinition):
        raise ValueError("export requires a resolved Exporter Plugin binding")
    return binding.factory


def configured_exporter_bindings(config, activations=None) -> tuple[PluginActivation, ...]:
    if activations is not None:
        return tuple(activations)
    catalog = frozen_catalog()
    bindings = []
    for item in config.results.exporters:
        activation = catalog.activate(
            {
                "name": item.kind,
                "plugin": f"builtin/{item.kind}-exporter",
                "config": item.model_dump(mode="json", exclude={"kind"}),
            },
            expected_scope="execution",
        )
        bindings.append(_activate_exporter(activation))
    return tuple(bindings)
