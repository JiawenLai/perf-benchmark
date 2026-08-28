from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    ProgressColumn,
    SpinnerColumn,
    Task,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.table import Table
from rich.text import Text

from perf_benchmark.application.preparation.trial_assembly import canonical_execution_workload

_SESSION_WORKLOAD_KINDS = {"fixed-active-sessions", "session-request-rate"}


@dataclass(frozen=True, slots=True)
class _ProgressSnapshot:
    run_id: str
    trial_id: str
    workload_kind: str
    workload: dict
    selection: dict
    trial_number: int
    total: int | None
    done: int
    succeeded: int
    failed: int
    online_observation: dict | None = None


class _RateColumn(ProgressColumn):
    def render(self, task: Task) -> Text:
        unit = task.fields.get("unit", "item")
        speed = task.speed
        if speed is None:
            elapsed = getattr(task, "elapsed", None) or 0.0
            speed = task.completed / elapsed if elapsed > 0 else 0.0
        value = f"{speed:.2f}"
        return Text(f"{value} {unit}/s", style="progress.data.speed")


class _CompletionColumn(MofNCompleteColumn):
    def render(self, task: Task) -> Text:
        if task.total is None:
            return Text(f"{task.completed}/∞", style="progress.data.completed")
        return super().render(task)


class _OutcomeColumn(ProgressColumn):
    def render(self, task: Task) -> Text:
        succeeded = task.fields.get("succeeded", 0)
        failed = task.fields.get("failed", 0)
        style = "red" if failed else "green"
        return Text(f"ok {succeeded} · failed {failed}", style=style)


class _ObservationColumn(ProgressColumn):
    def render(self, task: Task) -> Text:
        text = task.fields.get("observation", "")
        return Text(text, style="dim") if text else Text("")


def run_with_console(config, runner):
    return asyncio.run(_run(config, runner))


def headless_run_runner(run_benchmark):
    """Return a runner that executes one headless Run through shared Run Control."""
    from perf_benchmark.application.run.run_control import RunControlService, RunControlState
    from perf_benchmark.application.run.run_service import HeadlessRunRequest, HeadlessRunService

    service = RunControlService(HeadlessRunService(runner=run_benchmark))

    async def runner(config):
        run_id = uuid.uuid4().hex
        await service.create(run_id, HeadlessRunRequest(config, run_id))
        record = await service.wait(run_id)
        if record.state is not RunControlState.COMPLETED:
            raise RuntimeError(record.error or f"Run {run_id} ended in {record.state.value}")
        return record.result

    return runner


async def _run(config, runner):
    results = config.results
    if not any(item.kind == "console" for item in results.reporters):
        return await runner(config)
    console = Console()
    workload = canonical_execution_workload(config)
    sessions = getattr(workload, "kind", None) in _SESSION_WORKLOAD_KINDS
    bounded = getattr(workload, "duration_s", None) is None
    _print_run_plan(config, console)
    progress = Progress(
        SpinnerColumn(style="cyan"),
        BarColumn(),
        _CompletionColumn(),
        _OutcomeColumn(),
        _RateColumn(),
        _ObservationColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(compact=True),
        console=console,
        transient=True,
        disable=not console.is_terminal,
        expand=True,
    )
    with progress:
        progress_id = progress.add_task(
            "Running", total=None, unit="request", succeeded=0, failed=0, observation=""
        )
        job = asyncio.create_task(runner(config))
        current_trial = None
        while not job.done():
            snapshot = await asyncio.to_thread(_progress_snapshot, results.database, sessions)
            if snapshot:
                total = snapshot.total if bounded else None
                if snapshot.trial_id != current_trial:
                    progress.console.print(_trial_heading(snapshot, config, sessions))
                    progress.reset(
                        progress_id,
                        total=total,
                        completed=snapshot.done,
                        unit="session" if sessions else "request",
                        succeeded=snapshot.succeeded,
                        failed=snapshot.failed,
                        observation=_format_observation(snapshot.online_observation),
                    )
                    current_trial = snapshot.trial_id
                progress.update(
                    progress_id,
                    total=total,
                    completed=snapshot.done,
                    succeeded=snapshot.succeeded,
                    failed=snapshot.failed,
                    observation=_format_observation(snapshot.online_observation),
                )
            await asyncio.sleep(0.2)
        result = await job
        summary = result.trials[-1].summary
        done = summary.sessions_completed + summary.sessions_failed if sessions else summary.total
        succeeded = summary.sessions_completed if sessions else summary.succeeded
        failed = summary.sessions_failed if sessions else summary.failed
        progress.update(
            progress_id,
            total=done if bounded else None,
            completed=done,
            succeeded=succeeded,
            failed=failed,
        )
        progress.refresh()
    return result


def _progress_snapshot(path: Path, sessions: bool):
    try:
        with sqlite3.connect(path) as connection:
            row = connection.execute(
                "SELECT trial_id, run_id, workload_kind, workload_config_json, "
                "selection_id, prepared_workload_identity, selected_ids_hash, "
                "warmup_rank_start, warmup_rank_count, warmup_ids_hash, "
                "measured_rank_start, measured_rank_count, measured_ids_hash, "
                "diagnostics_json "
                "FROM trials "
                "WHERE status='running' ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            table = "session_results" if sessions else "logical_requests"
            counts = connection.execute(
                f"SELECT COUNT(*), COALESCE(SUM(outcome='success'), 0), "
                f"COALESCE(SUM(outcome='failed'), 0) FROM {table} "
                "WHERE trial_id=? AND outcome IS NOT NULL",
                (row[0],),
            ).fetchone()
            selection = {
                "selection_id": row[4],
                "prepared_workload_identity": row[5],
                "selected_ids_hash": row[6],
                "warmup": {
                    "rank_start": row[7],
                    "count": row[8],
                    "ids_hash": row[9],
                },
                "measured": {
                    "rank_start": row[10],
                    "count": row[11],
                    "ids_hash": row[12],
                },
            }
            diagnostics = json.loads(row[13] or "{}")
            observation = diagnostics.get("online_observation")
            if observation is not None and not isinstance(observation, dict):
                observation = None
            trial_number = connection.execute(
                "SELECT COUNT(*) FROM trials WHERE run_id=?", (row[1],)
            ).fetchone()[0]
            return _ProgressSnapshot(
                run_id=row[1],
                trial_id=row[0],
                workload_kind=row[2],
                workload=json.loads(row[3] or "{}"),
                selection=selection,
                trial_number=int(trial_number),
                total=(selection["warmup"]["count"] or 0)
                + (selection["measured"]["count"] or 0),
                done=int(counts[0]),
                succeeded=int(counts[1]),
                failed=int(counts[2]),
                online_observation=observation,
            )
    except (OSError, sqlite3.Error, json.JSONDecodeError, TypeError):
        return None


def _format_observation(observation: dict | None) -> str:
    if not observation:
        return ""
    if observation.get("phase") != "measured":
        return f"tool phase={observation.get('phase', '?')}"
    unavailable = observation.get("unavailable") or {}

    def field(name: str, label: str, render) -> str:
        if name in unavailable or observation.get(name) is None:
            return f"{label}=n/a"
        return f"{label}={render(observation[name])}"

    in_flight = observation.get("in_flight")
    inflight = (
        "inflight=n/a"
        if in_flight is None
        else f"inflight={in_flight}/{observation.get('max_in_flight') or '?'}"
    )
    healthy = observation.get("client_healthy")
    health = (
        "health=n/a"
        if healthy is None
        else (
            "health=ok"
            if healthy
            else "health=fail:" + ",".join(observation.get("failing_checks") or ())
        )
    )
    return " · ".join(
        (
            field("process_rss_bytes", "rss_b", lambda v: f"{int(v)}"),
            field("process_cpu_percent", "cpu", lambda v: f"{float(v):.1f}%"),
            field("fd_utilization", "fd", lambda v: f"{float(v):.2f}"),
            inflight,
            field("event_loop_lag_ms", "loop_ms", lambda v: f"{float(v):.1f}"),
            field("dispatch_lag_ms", "dispatch_ms", lambda v: f"{float(v):.1f}"),
            health,
        )
    )


def _print_run_plan(config, console: Console) -> None:
    target, dataset, workload, results = (
        config.target,
        config.dataset,
        canonical_execution_workload(config),
        config.results,
    )
    table = Table(title="Benchmark Plan", show_header=False, box=None, padding=(0, 1))
    table.add_column(style="bold cyan", no_wrap=True)
    table.add_column()
    endpoint = f"{target.base_url.rstrip('/')}/{target.protocol.endpoint.lstrip('/')}"
    table.add_row(
        "Target", f"{target.model or 'auto-discover'} · {target.protocol.kind} · {endpoint}"
    )
    dataset_source = dataset.path or dataset.generation.kind
    table.add_row("Dataset", f"{dataset_source} · {dataset.profile or 'profile-free'}")
    table.add_row("Workload", f"{workload.kind} · {_workload_parameters(workload)}")
    selection = config.selection
    if selection is not None:
        policy = "all"
        if selection.minimum_input_tokens is not None or selection.maximum_input_tokens is not None:
            policy = "input-token-bounds"
        if selection.user_quota is not None:
            policy = f"{policy}+user-quota"
        selected = f"demand={config.trials.measured_candidates_count.root}"
        table.add_row(
            "Selection", f"{policy} · {selected} · order=default"
        )
    table.add_row("Trials", _trial_plan(config))
    destinations = ["local"]
    if results.remote_enabled:
        destinations.append("remote")
    table.add_row("Results", f"{'+'.join(destinations)} · {results.database}")
    console.print(table)


def _trial_heading(snapshot: _ProgressSnapshot, config, sessions: bool) -> Text:
    planned = _planned_trial_count(config)
    position = (
        f"{snapshot.trial_number}/{planned}"
        if planned is not None
        else f"{snapshot.trial_number}/adaptive"
    )
    unit = "sessions" if sessions else "requests"
    count = snapshot.total if snapshot.total is not None else "duration-bound"
    details = _workload_parameters(snapshot.workload)
    length_pair = snapshot.selection.get("length_pair")
    if length_pair:
        details += f" · input/output={length_pair[0]}/{length_pair[1]} tokens"
    return Text.from_markup(
        f"[bold cyan]Trial {position}[/] · {snapshot.workload_kind} · {details} · {count} {unit}"
    )


def _trial_plan(config) -> str:
    count = _planned_trial_count(config)
    if count is None:
        return "adaptive capacity search"
    trials = config.trials
    return f"{count} trial{'s' if count != 1 else ''}" + (
        " · concurrency points" if len(trials.point_capacities) > 1 else ""
    )


def _planned_trial_count(config) -> int | None:
    trials = config.trials
    return len(trials.point_capacities) * trials.repetitions


def _workload_parameters(workload) -> str:
    get = (
        workload.get
        if isinstance(workload, dict)
        else lambda name, default=None: getattr(workload, name, default)
    )
    fields = {
        "fixed-concurrency": (("concurrency", "concurrency"),),
        "request-rate": (
            ("request_rate", "request rate"),
            ("max_in_flight_requests", "max in-flight"),
        ),
        "historical-replay": (
            ("time_scale", "time scale"),
            ("max_in_flight_requests", "max in-flight"),
        ),
        "fixed-active-sessions": (
            ("active_sessions", "active sessions"),
            ("max_in_flight_requests", "max in-flight"),
        ),
        "session-request-rate": (
            ("request_rate", "request rate"),
            ("max_active_sessions", "max active sessions"),
            ("max_in_flight_requests", "max in-flight"),
        ),
    }.get(get("kind"), ())
    values = [f"{label}={get(name)}" for name, label in fields if get(name) is not None]
    duration = get("duration_s")
    if duration is not None:
        values.append(f"duration={duration}s")
    return " · ".join(values) or "default parameters"


def _enum_value(value) -> str:
    return str(getattr(value, "value", value))
