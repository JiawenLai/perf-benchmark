from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console
from rich.table import Table

from perf_benchmark.results.evidence import iter_sweep_point_evidence
from perf_benchmark.results.formulas import WINDOW_LABELS, WINDOW_ORDER
from perf_benchmark.results.metric_catalog import REPORT_STATISTIC_ORDER, STATISTIC_LABELS
from perf_benchmark.results.report_facts import read_report_fact_identities
from perf_benchmark.results.reporting.matrix import (
    unavailable_metric_points,
    visible_metric_definitions,
)

_SUPPRESS_STDOUT = ContextVar("suppress_console_reporter_stdout", default=False)


@contextmanager
def suppress_stdout_report():
    """TUI Host already paints SUMMARY; skip the default stdout Console."""

    token = _SUPPRESS_STDOUT.set(True)
    try:
        yield
    finally:
        _SUPPRESS_STDOUT.reset(token)


def print_console_report(result, config, console: Console | None = None) -> None:
    if console is None and _SUPPRESS_STDOUT.get():
        return
    console = console or Console(width=max(Console().size.width, 140))
    _print_sweep_points(console, result)
    for trial in result.trials:
        workload = getattr(trial, "workload", None) or SimpleNamespace(kind="unknown")
        console.print(
            f"[bold]Run[/bold] {result.run_id}  [bold]Trial[/bold] {trial.trial_id}  "
            f"[bold]Workload[/bold] {_enum_value(workload.kind)}"
        )
        _print_load_overview(console, trial.summary)
        _print_metric_statistics(console, trial.summary)
        _print_operational_overview(console, trial.summary)
        _print_window_unavailability(console, trial.summary)
        _print_metric_unavailability(console, trial.summary)
    _print_persisted_facts(console, result)
    if result.capacity_search is not None:
        tested = ", ".join(
            f"{value}={'pass' if passed else 'fail'}"
            for value, passed in result.capacity_search.tested
        )
        maximum = result.capacity_search.maximum_acceptable_concurrency
        console.print(
            f"Maximum acceptable concurrency: {maximum if maximum is not None else 'none'} "
            f"| tested: {tested}"
        )


def _window_matrix(summary) -> dict:
    return getattr(summary, "window_metrics", None) or {}


def _metric_point_metadata(summary) -> dict:
    return getattr(summary, "metric_point_metadata", None) or {}


def _matrix_table(title: str) -> Table:
    table = Table(title=title, title_style="bold", border_style="blue")
    table.add_column("Metric", style="dim")
    table.add_column("Statistic", style="dim")
    table.add_column("Unit")
    for window in WINDOW_ORDER:
        table.add_column(WINDOW_LABELS[window], justify="right")
    return table


def _print_load_overview(console: Console, summary) -> None:
    matrix = _window_matrix(summary)
    table = _matrix_table("Load Overview")
    for definition in visible_metric_definitions("load", matrix):
        table.add_row(
            definition.label,
            STATISTIC_LABELS["value"],
            definition.unit,
            *(
                _scalar_cell(
                    matrix.get(window, {}).get(definition.name, {}), definition.unit
                )
                for window in WINDOW_ORDER
            ),
        )
    console.print(table)


def _print_metric_statistics(console: Console, summary) -> None:
    matrix = _window_matrix(summary)
    table = _matrix_table("Latency & Throughput Statistics")
    for definition in visible_metric_definitions("distribution", matrix):
        for statistic in REPORT_STATISTIC_ORDER:
            if statistic not in definition.statistics:
                continue
            table.add_row(
                definition.label,
                STATISTIC_LABELS[statistic],
                "samples" if statistic == "n" else definition.unit,
                *(
                    _distribution_cell(
                        matrix.get(window, {}).get(definition.name, {}),
                        statistic,
                        definition.unit,
                    )
                    for window in WINDOW_ORDER
                ),
            )
    console.print(table)


def _distribution_cell(values: dict, statistic: str, unit: str) -> str:
    if statistic != "n":
        if statistic in values and values.get(statistic) is None:
            return "unavailable"
        return _matrix_value(values.get(statistic), unit)
    valid, eligible = values.get("n"), values.get("eligible_n")
    if valid is None:
        return "-"
    return f"{int(valid):,}" if eligible is None else f"{int(valid):,}/{int(eligible):,}"


def _print_operational_overview(console: Console, summary) -> None:
    matrix = _window_matrix(summary)
    table = _matrix_table("Request, Session, Cache & Concurrency")
    for definition in visible_metric_definitions("operational", matrix):
        table.add_row(
            definition.label,
            STATISTIC_LABELS["value"],
            definition.unit,
            *(
                _scalar_cell(
                    matrix.get(window, {}).get(definition.name, {}), definition.unit
                )
                for window in WINDOW_ORDER
            ),
        )
    console.print(table)


def _print_window_unavailability(console: Console, summary) -> None:
    metadata = getattr(summary, "window_metadata", None) or {}
    unavailable = [
        f"{WINDOW_LABELS.get(window, window)}: "
        f"{values.get('unavailable_reason') or 'unavailable'}"
        for window, values in metadata.items()
        if not values.get("available", False)
    ]
    if unavailable:
        console.print("Unavailable windows: " + "; ".join(unavailable), style="dim")


def _print_metric_unavailability(console: Console, summary) -> None:
    unavailable = unavailable_metric_points(_metric_point_metadata(summary), WINDOW_LABELS)
    if unavailable:
        console.print("Unavailable metric points: " + "; ".join(unavailable), style="dim")


def _matrix_value(value, unit: str) -> str:
    if value is None:
        return "-"
    if unit in {"requests", "attempts", "sessions", "samples", "tokens", "turns"}:
        return f"{int(value):,}"
    if unit == "ratio":
        return f"{float(value) * 100:.2f}%"
    numeric = float(value)
    if numeric and (abs(numeric) >= 1e9 or abs(numeric) < 1e-3):
        return f"{numeric:.3e}"
    return f"{numeric:.3f}"


def _scalar_cell(values: dict, unit: str) -> str:
    if "value" in values and values.get("value") is None:
        return "unavailable"
    return _matrix_value(values.get("value"), unit)


def _print_sweep_points(console, result) -> None:
    if getattr(result, "result_db", None) is None:
        return
    table = Table(title="Sweep Point robust evidence")
    for column in (
        "Point", "Metric", "Statistic", "Value", "Unit", "Status", "Samples", "Reason",
    ):
        table.add_column(column)
    found = False
    for evidence in iter_sweep_point_evidence(result.result_db):
        for item in evidence.metrics:
            if item.availability != "unavailable" and item.statistic_kind not in {
                "median", "mad", "bootstrap_median_ci_lower", "bootstrap_median_ci_upper",
            }:
                continue
            found = True
            table.add_row(
                evidence.point_id,
                item.metric,
                item.statistic,
                "-" if item.value is None else _number(item.value),
                item.unit,
                item.availability,
                f"{item.valid_sample_count or 0}/{item.expected_sample_count or 0} "
                f"(missing {item.missing_sample_count or 0})",
                item.unavailable_reason or "-",
            )
    if found:
        console.print(table)


def _print_persisted_facts(console, result) -> None:
    database = getattr(result, "result_db", None)
    if database is None:
        return
    run_id = getattr(result, "run_id", result.trials[0].trial_id.rsplit("-trial-", 1)[0])
    path = Path(database).resolve()
    with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as connection:
        run = connection.execute(
            "SELECT effective_config_json, diagnostics_json FROM runs WHERE run_id=?",
            (run_id,),
        ).fetchone()
        rows = read_report_fact_identities(
            connection,
            tuple(trial.trial_id for trial in result.trials),
        )
    if not rows:
        return
    if run is not None:
        config = json.loads(run[0])
        diagnostics = json.loads(run[1])
        table = Table(title="Persisted Run Configuration")
        table.add_column("Target")
        table.add_column("Effective config")
        table.add_column("Diagnostics")
        table.add_row(
            str(config.get("target", {})),
            json.dumps(config, ensure_ascii=False, sort_keys=True),
            json.dumps(diagnostics, ensure_ascii=False, sort_keys=True),
        )
        console.print(table)
    table = Table(title="Persisted Run and Trial Facts")
    for column in (
        "Trial", "Prepared Dataset", "Selection", "Prepared Workload", "Allocation", "Scheduling",
    ):
        table.add_column(column)
    for row in rows:
        table.add_row(*(str(value) for value in row))
    console.print(table)


def _number(value) -> str:
    return "-" if value is None else f"{value:.2f}"


def _enum_value(value) -> str:
    return str(getattr(value, "value", value))
