"""Chassis Sweep Point history in the TUI transcript.

Unofficial freeze is display-only. Compare columns come from Result Projection.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from perf_benchmark.core.models import MetricName
from perf_benchmark.tui.live import UNOFFICIAL_CHARTS, render_unofficial_chart


def render_frozen_unofficial(
    display: str,
    snapshot: Mapping[str, tuple[float, ...]] | None = None,
) -> Panel:
    """Archive one Trial's unofficial live strip as scrollable display-only history."""

    heading = Text("unofficial · frozen live · display-only", style="bold yellow")
    note = Text("not Result Projection · scroll history only", style="dim")
    body = display.strip()
    if body:
        content: object = Group(heading, note, Text(body))
    elif snapshot:
        charts = [
            render_unofficial_chart(label, unit, snapshot.get(key, ()))
            for key, label, unit in UNOFFICIAL_CHARTS
        ]
        content = Group(heading, note, *charts)
    else:
        content = Group(heading, note)
    return Panel(
        content,
        title="unofficial frozen live · display-only",
        subtitle="display-only · not Projection",
        border_style="green",
        padding=(0, 1),
    )


def render_sweep_compare(trials: Sequence[object]) -> Table:
    """Columns are Sweep Points; cells are Projection window metrics, never unofficial AM."""

    table = Table(
        title="Sweep compare · Result Projection",
        title_style="bold cyan",
        box=None,
        padding=(0, 1),
        expand=True,
    )
    table.add_column("Metric", style="dim", no_wrap=True)
    for index, trial in enumerate(trials, start=1):
        table.add_column(_column_label(trial, index), justify="right", no_wrap=True)
    rows = (
        ("trial", lambda trial, index: str(getattr(trial, "trial_id", f"point {index}"))),
        ("offered", lambda trial, _i: _fmt(_metric(trial, "offered"))),
        ("succeeded", lambda trial, _i: _fmt(_metric(trial, "succeeded"))),
        ("TTFT p50", lambda trial, _i: _fmt(_metric(trial, "ttft", "p50"))),
        ("TPOT p50", lambda trial, _i: _fmt(_metric(trial, "tpot", "p50"))),
        ("decode p50", lambda trial, _i: _fmt(_metric(trial, MetricName.DECODE_THROUGHPUT.value, "p50"))),
    )
    for label, getter in rows:
        table.add_row(label, *[getter(trial, i) for i, trial in enumerate(trials, start=1)])
    return table


def _column_label(trial: object, index: int) -> str:
    concurrency = _trial_concurrency(trial)
    if concurrency is not None:
        return f"c={concurrency}"
    return str(getattr(trial, "trial_id", None) or f"point {index}")


def _trial_concurrency(trial: object) -> object:
    workload = getattr(trial, "workload", None)
    return getattr(workload, "concurrency", None)


def _overall(trial: object) -> Mapping[str, object]:
    summary = getattr(trial, "summary", None)
    windows = getattr(summary, "window_metrics", None) or {}
    if not isinstance(windows, Mapping):
        return {}
    overall = windows.get("overall") or {}
    return overall if isinstance(overall, Mapping) else {}


def _metric(trial: object, name: str, statistic: str = "value") -> object:
    cell = _overall(trial).get(name) or {}
    if isinstance(cell, Mapping):
        return cell.get(statistic)
    return None


def _fmt(value: object) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:g}"
    return str(value)
