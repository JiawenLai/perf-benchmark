from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn
from rich.table import Table

from perf_benchmark.config import (
    FixedActiveSessionsConfig,
    SessionRequestRateConfig,
)


_SESSION_WORKLOADS = (FixedActiveSessionsConfig, SessionRequestRateConfig)
_CAPACITY_FIELDS = ("concurrency", "active_sessions", "max_active_sessions", "clients")
_LATENCY_DISTRIBUTIONS = (("TTFT", "ttft"), ("TPOT", "tpot"), ("ITL", "itl"), ("E2EL", "e2e"))


def run_with_console(config, runner):
    return asyncio.run(_run(config, runner))


async def _run(config, runner):
    output = getattr(config, "output", None)
    if not getattr(output, "console", False):
        return await runner(config)
    console = Console(width=max(Console().size.width, 140))
    sessions = isinstance(config.workload, _SESSION_WORKLOADS)
    bounded = getattr(config.workload, "duration_s", None) is None
    progress = Progress(
        SpinnerColumn(), TextColumn("{task.description}"), BarColumn(), TaskProgressColumn(),
        TextColumn("{task.fields[counts]}"), console=console, transient=True,
        disable=not console.is_terminal,
    )
    with progress:
        progress_id = progress.add_task("Running[perf]", total=None, counts="")
        job = asyncio.create_task(runner(config))
        current_trial = None
        while not job.done():
            snapshot = await asyncio.to_thread(_progress_snapshot, output.result_db, sessions)
            if snapshot:
                trial_id, total, done, succeeded, failed = snapshot
                total = total if bounded else None
                description = f"Running[perf] {trial_id[-10:]}"
                if trial_id != current_trial:
                    progress.reset(progress_id, total=total, completed=done, description=description)
                    current_trial = trial_id
                progress.update(
                    progress_id, total=total, completed=done, description=description,
                    counts=f"ok={succeeded} failed={failed}",
                )
            await asyncio.sleep(0.2)
        result = await job
        summary = result.trials[-1].summary
        done = summary.sessions_completed + summary.sessions_failed if sessions else summary.total
        succeeded = summary.sessions_completed if sessions else summary.succeeded
        failed = summary.sessions_failed if sessions else summary.failed
        progress.update(
            progress_id, total=done if bounded else None, completed=done,
            counts=f"ok={succeeded} failed={failed}",
        )
        progress.refresh()
    print_console_report(result, config, console)
    return result


def _progress_snapshot(path: Path, sessions: bool):
    try:
        with sqlite3.connect(path) as connection:
            row = connection.execute(
                "SELECT trial_id, selection_manifest_json FROM trials "
                "WHERE status='running' ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            table = "session_results" if sessions else "request_results"
            counts = connection.execute(
                f"SELECT COUNT(*), COALESCE(SUM(outcome='success'), 0), "
                f"COALESCE(SUM(outcome='failed'), 0) FROM {table} "
                "WHERE trial_id=? AND outcome IS NOT NULL", (row[0],),
            ).fetchone()
            total = json.loads(row[1] or "{}").get("rank_count")
            return row[0], total, *map(int, counts)
    except (OSError, sqlite3.Error, json.JSONDecodeError):
        return None


def print_console_report(result, config, console: Console | None = None) -> None:
    console = console or Console(width=max(Console().size.width, 140))
    for trial in result.trials:
        summary, workload_config = trial.summary, getattr(trial, "workload", None) or config.workload
        duration = summary.succeeded / summary.request_throughput if summary.request_throughput else 0
        overview = _table("Performance Overview", ("Metric", "Value"))
        values = (
            ("Run / Trial", f"{result.run_id} / {trial.trial_id}"),
            ("Test Duration (s)", _number(duration)),
            ("Workload / Concurrency", f"{workload_config.kind} / {_capacity(workload_config)}"),
            ("Requests (success/total)", f"{summary.succeeded}/{summary.total}"),
            ("Goodput %", _number(summary.goodput.percentage)),
            ("Avg Input / Output Tokens", f"{_number(summary.mean_input_tokens)} / {_number(summary.mean_output_tokens)}"),
            ("Total Input / Output Tokens", f"{summary.total_prompt_tokens or 0} / {summary.total_completion_tokens or 0}"),
            ("Request Throughput (req/s)", _number(summary.request_throughput)),
            ("Prefill Throughput (tok/s)", _number(getattr(getattr(summary, "prefill_throughput", None), "mean", None))),
            ("Decode Throughput (tok/s)", _number(summary.decode_throughput.mean)),
            ("Output / Total Throughput (tok/s)", f"{_number(summary.output_token_throughput)} / {_number(summary.total_token_throughput)}"),
        )
        for row in values:
            overview.add_row(*row)
        console.print(overview)
        latency = _table(
            "Latency Metrics (ms) — TPOT uses ms/token", ("Metric", "Mean", "Trimmed mean (10% each tail)", "Median", "P90", "P95", "P99", "Max", "Min")
        )
        for label, field in _LATENCY_DISTRIBUTIONS:
            latency.add_row(label, *_distribution(getattr(summary, field)))
        console.print(latency)
        throughput = _table(
            "Throughput Metrics (tok/s)",
            ("Metric", "Arithmetic mean", "Trimmed mean (10% each tail)", "Harmonic mean (1 / mean TPOT)", "Median", "P10", "P5", "P1", "Max", "Min"),
        )
        throughput.add_row(
            "Prefill",
            *_distribution(getattr(summary, "prefill_throughput", None), lower_tail=True),
            "-",
        )
        decode = summary.decode_throughput
        throughput.add_row(
            "Decode",
            _number(decode.mean),
            _number(getattr(decode, "trimmed_mean_10pct", None)),
            _number(getattr(summary, "decode_throughput_harmonic_mean", None)),
            _number(decode.p50), _number(getattr(decode, "p10", None)),
            _number(getattr(decode, "p5", None)), _number(getattr(decode, "p1", None)),
            _number(decode.maximum), _number(decode.minimum),
        )
        console.print(throughput)
        speculative = _table("Speculative Decoding", ("Metric", "Value"))
        speculative.add_row(
            "Decoded Tokens / Iter",
            _number(getattr(summary, "avg_decoded_tokens_per_iter", None)),
        )
        speculative.add_row(
            "Speculative Acceptance Rate",
            _percent(getattr(summary, "approx_spec_acceptance_rate", None)),
        )
        console.print(speculative)
        workload = _table(
            "Workload Throughput",
            ("Metric", "Overall", "Last 30s", "Steady (drop 20%)"),
        )
        windows = getattr(summary, "workload_windows", None) or {}
        for metric, label in (
            ("rps", "RPS (req/s)"),
            ("prompt", "Total input / prompt tok/s"),
            ("new_prompt", "New prompt tok/s"),
            ("cached_prompt", "Cached prompt tok/s"),
            ("completion", "Output / completion tok/s"),
            ("total", "Total input + output tok/s"),
        ):
            workload.add_row(
                label,
                *(_number(windows.get(window, {}).get(metric)) for window in ("overall", "last30s", "steady")),
            )
        console.print(workload)
    if result.capacity_search is not None:
        tested = ", ".join(
            f"{value}={'pass' if passed else 'fail'}"
            for value, passed in result.capacity_search.tested
        )
        maximum = result.capacity_search.maximum_acceptable_concurrency
        console.print(
            f"Maximum acceptable concurrency: {maximum if maximum is not None else 'none'} "
            f"| method: {config.sweep.search_method.value} | tested: {tested}"
        )


def _table(title: str, columns: tuple[str, ...]) -> Table:
    table = Table(title=title, title_style="bold", border_style="blue")
    for index, column in enumerate(columns):
        table.add_column(column, style="dim" if index == 0 else None, justify="left" if index == 0 else "right")
    return table


def _distribution(value, *, lower_tail: bool = False) -> tuple[str, ...]:
    if value is None:
        return ("-",) * 8
    return tuple(_number(item) for item in (
        value.mean, getattr(value, "trimmed_mean_10pct", None), value.p50,
        *(getattr(value, name, None) for name in (
            ("p10", "p5", "p1") if lower_tail else ("p90", "p95", "p99")
        )), value.maximum, value.minimum,
    ))


def _number(value) -> str:
    return "-" if value is None else f"{value:.2f}"


def _percent(value) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def _capacity(workload) -> str:
    return next((str(getattr(workload, name)) for name in _CAPACITY_FIELDS if hasattr(workload, name)), "N/A")
