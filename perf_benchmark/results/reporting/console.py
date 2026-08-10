from __future__ import annotations

import sqlite3
import json
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console
from rich.table import Table

from perf_benchmark.core.models import MetricName
from perf_benchmark.results.evidence import iter_sweep_point_evidence
from perf_benchmark.results.report_facts import read_report_fact_identities


_SESSION_WORKLOAD_KINDS = {"fixed-active-sessions", "session-request-rate"}
_CAPACITY_FIELDS = ("concurrency", "active_sessions", "max_active_sessions", "clients")
_LATENCY_DISTRIBUTIONS = (("TTFT", "ttft"), ("TPOT", "tpot"), ("ITL", "itl"), ("E2EL", "e2e"))


def print_console_report(result, config, console: Console | None = None) -> None:
    console = console or Console(width=max(Console().size.width, 140))
    _print_sweep_points(console, result)
    for trial in result.trials:
        summary = trial.summary
        workload = getattr(trial, "workload", None) or SimpleNamespace(
            kind="unknown", concurrency=None, active_sessions=None, max_in_flight_requests=None
        )
        _print_trial_summary(console, result.run_id, trial.trial_id, summary, workload)
        session = _is_session_workload(workload, summary)
        if session:
            _print_session_summary(console, summary)
        _print_token_summary(console, summary)
        _print_latency_summary(console, summary, include_session=session)
        _print_processing_throughput(console, summary)
        _print_speculative_decoding(console, summary)
        _print_workload_windows(console, summary)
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
    for column in ("Trial", "Prepared Dataset", "Selection", "Prepared Workload", "Allocation", "Scheduling"):
        table.add_column(column)
    for row in rows:
        table.add_row(*(str(value) for value in row))
    console.print(table)


def _print_sweep_points(console, result) -> None:
    if getattr(result, "result_db", None) is None:
        return
    table = Table(title="Sweep Point robust evidence")
    for column in ("Point", "Metric", "Statistic", "Value", "Unit", "Status", "Samples", "Reason"):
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
                "—" if item.value is None else _number(item.value),
                item.unit,
                item.availability,
                f"{item.valid_sample_count or 0}/{item.expected_sample_count or 0} "
                f"(missing {item.missing_sample_count or 0})",
                item.unavailable_reason or "—",
            )
    if found:
        console.print(table)


def _print_trial_summary(console, run_id: str, trial_id: str, summary, workload) -> None:
    success_rate = summary.succeeded / summary.total if summary.total else 0.0
    goodput = summary.goodput
    rows = (
        ("Run ID", run_id),
        ("Trial ID", trial_id),
        ("Workload", _enum_value(workload.kind)),
        (_capacity_label(workload), _capacity(workload)),
        ("Duration", f"{_number(_duration(summary))} s"),
        (
            "Requests",
            f"{_count(summary.succeeded)} succeeded / {_count(summary.failed)} failed / "
            f"{_count(summary.total)} total ({_percent(success_rate)})",
        ),
        (
            "Demand / execution",
            f"{_count(getattr(summary, 'offered', summary.total))} offered / "
            f"{_count(getattr(summary, 'admitted', None))} admitted / "
            f"{_count(getattr(summary, 'rejected', None))} rejected / "
            f"{_count(getattr(summary, 'expired', None))} expired / "
            f"{_count(getattr(summary, 'attempts', None))} attempts / "
            f"{_count(getattr(summary, 'retries', None))} retries / "
            f"{_count(getattr(summary, 'unmet_permits', None))} unmet permits",
        ),
        ("Request throughput", f"{_number(summary.request_throughput)} req/s"),
        (
            "Goodput",
            f"{_count(getattr(goodput, 'qualified', None))}/{_count(summary.succeeded)} qualified "
            f"· {_number(getattr(goodput, 'rate', None))} req/s "
            f"· {'-' if goodput.percentage is None else f'{goodput.percentage:.1f}%'}",
        ),
    )
    _print_table(console, "Trial Summary", ("Metric", "Value"), rows)


def _print_session_summary(console, summary) -> None:
    rows = (
        (
            "Sessions",
            f"{_count(getattr(summary, 'sessions_completed', None))} completed / "
            f"{_count(getattr(summary, 'sessions_failed', None))} failed / "
            f"{_count(getattr(summary, 'sessions_started', None))} started",
        ),
        ("Session success rate", _percent(getattr(summary, "session_success_rate", None))),
        (
            "Session arrival rate",
            f"{_number(getattr(summary, 'session_arrival_rate', None))} sessions/s",
        ),
    )
    _print_table(console, "Session Summary", ("Metric", "Value"), rows)


def _print_token_summary(console, summary) -> None:
    prompt_total = getattr(summary, "total_prompt_tokens", None)
    completion_total = getattr(summary, "total_completion_tokens", None)
    rows = (
        (
            "Input / prompt",
            prompt_total,
            getattr(summary, "mean_input_tokens", None),
            "input_token_throughput",
        ),
        (
            "  New prompt",
            getattr(summary, "total_new_prompt_tokens", None),
            None,
            "new_prompt_throughput",
        ),
        (
            "  Cached prompt",
            getattr(summary, "total_cached_tokens", None),
            None,
            "cached_prompt_throughput",
        ),
        (
            "Output / completion",
            completion_total,
            getattr(summary, "mean_output_tokens", None),
            "output_token_throughput",
        ),
        (
            "Input + output",
            _sum_optional(prompt_total, completion_total),
            _sum_optional(
                getattr(summary, "mean_input_tokens", None),
                getattr(summary, "mean_output_tokens", None),
            ),
            "total_token_throughput",
        ),
    )
    values = [
        (label, _count(total), _number(mean), _rate(getattr(summary, field, None), "tok/s"))
        for label, total, mean, field in rows
    ]
    mean_output_rate = getattr(summary, "mean_output_throughput", None)
    if mean_output_rate is not None:
        values.append(("Mean per-request output rate", "-", "-", _rate(mean_output_rate, "tok/s")))
    _print_table(
        console,
        "Token Volume & Throughput",
        ("Token category", "Total tokens", "Mean / request", "Global throughput"),
        values,
    )


def _print_latency_summary(console, summary, *, include_session: bool) -> None:
    distributions = list(_LATENCY_DISTRIBUTIONS)
    if include_session:
        distributions.append(("Session", "session_duration"))
    rows = [
        (
            label,
            "ms/token" if field == "tpot" else "ms",
            *_distribution(getattr(summary, field, None)),
        )
        for label, field in distributions
    ]
    _print_table(
        console,
        "Latency Distribution",
        ("Metric", "Unit", "Mean", "Trimmed (10%)", "P50", "P90", "P95", "P99", "Max", "Min"),
        rows,
    )


def _print_processing_throughput(console, summary) -> None:
    prefill = getattr(summary, MetricName.PREFILL_THROUGHPUT.value, None)
    decode = getattr(summary, MetricName.DECODE_THROUGHPUT.value, None)
    rows = (
        ("Prefill (tok/s)", *_throughput_distribution(prefill)),
        (
            "Decode (tok/s)",
            *_throughput_distribution(
                decode,
                harmonic=getattr(summary, "decode_throughput_harmonic_mean", None),
                weighted=getattr(summary, "decode_throughput_token_weighted_mean", None),
            ),
        ),
    )
    _print_table(
        console,
        "Model Processing Throughput",
        ("Metric", "Mean", "Trimmed (10%)", "Harmonic", "Token weighted", "P50", "P10", "P5", "P1", "Max", "Min"),
        rows,
    )


def _print_speculative_decoding(console, summary) -> None:
    tokens_per_iter = getattr(summary, "avg_decoded_tokens_per_iter", None)
    acceptance_rate = getattr(summary, "approx_spec_acceptance_rate", None)
    if tokens_per_iter is None and acceptance_rate is None:
        return
    _print_table(
        console,
        "Speculative Decoding",
        ("Metric", "Value"),
        (
            ("Decoded tokens / iteration", _number(tokens_per_iter)),
            ("Approx. acceptance rate", _percent(acceptance_rate)),
        ),
    )


def _print_workload_windows(console, summary) -> None:
    windows = getattr(summary, "workload_windows", None) or {}
    if not any(windows.values()):
        return
    rows = [
        (
            label,
            *(
                _number(windows.get(window, {}).get(metric))
                for window in ("overall", "last30s", "steady")
            ),
        )
        for metric, label in (
            ("rps", "Requests (req/s)"),
            ("prompt", "Input / prompt (tok/s)"),
            ("new_prompt", "New prompt (tok/s)"),
            ("cached_prompt", "Cached prompt (tok/s)"),
            ("completion", "Output / completion (tok/s)"),
            ("total", "Input + output (tok/s)"),
        )
    ]
    _print_table(
        console,
        "Time-window Throughput",
        ("Metric", "Overall", "Last 30s", "Steady (drop first 20%)"),
        rows,
    )


def _print_table(console, title: str, columns: tuple[str, ...], rows) -> None:
    table = Table(title=title, title_style="bold", border_style="blue")
    for index, column in enumerate(columns):
        table.add_column(
            column, style="dim" if index == 0 else None, justify="left" if index == 0 else "right"
        )
    for row in rows:
        table.add_row(*row)
    console.print(table)


def _distribution(value) -> tuple[str, ...]:
    if value is None:
        return ("-",) * 8
    return tuple(
        _number(item)
        for item in (
            value.mean,
            getattr(value, "trimmed_mean_10pct", None),
            value.p50,
            value.p90,
            value.p95,
            value.p99,
            value.maximum,
            value.minimum,
        )
    )


def _throughput_distribution(value, *, harmonic=None, weighted=None) -> tuple[str, ...]:
    if value is None:
        return ("-", "-", _number(harmonic), _number(weighted), "-", "-", "-", "-", "-", "-")
    return tuple(
        _number(item)
        for item in (
            value.mean,
            getattr(value, "trimmed_mean_10pct", None),
            harmonic,
            weighted,
            value.p50,
            getattr(value, "p10", None),
            getattr(value, "p5", None),
            getattr(value, "p1", None),
            value.maximum,
            value.minimum,
        )
    )


def _number(value) -> str:
    return "-" if value is None else f"{value:.2f}"


def _count(value) -> str:
    return "-" if value is None else f"{int(value):,}"


def _percent(value) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def _rate(value, unit: str) -> str:
    return "-" if value is None else f"{_number(value)} {unit}"


def _sum_optional(left, right):
    return None if left is None or right is None else left + right


def _duration(summary):
    duration = getattr(summary, "duration_s", None)
    if duration is not None:
        return duration
    throughput = getattr(summary, "request_throughput", None)
    return summary.succeeded / throughput if throughput else 0.0


def _is_session_workload(workload, summary) -> bool:
    return _enum_value(workload.kind) in _SESSION_WORKLOAD_KINDS or bool(
        getattr(summary, "sessions_started", 0)
    )


def _enum_value(value) -> str:
    return str(getattr(value, "value", value))


def _capacity_label(workload) -> str:
    labels = {
        "concurrency": "Concurrency",
        "active_sessions": "Active sessions",
        "max_active_sessions": "Max active sessions",
        "clients": "Clients",
    }
    return next((labels[name] for name in _CAPACITY_FIELDS if hasattr(workload, name)), "Capacity")


def _capacity(workload) -> str:
    return next(
        (str(getattr(workload, name)) for name in _CAPACITY_FIELDS if hasattr(workload, name)),
        "N/A",
    )
