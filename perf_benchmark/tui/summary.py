"""SUMMARY tables come from Result Projection only. Never invent live P50."""

from __future__ import annotations

from io import StringIO

from rich.console import Console

from perf_benchmark.plugins.delivery.console_reporter.render import print_console_report

PROJECTION_REQUIRED = (
    "summary requires Result Projection; unofficial live numbers are not P50"
)


def has_projection_tables(result: object) -> bool:
    if getattr(result, "result_projection", None) is not None:
        return True
    for trial in getattr(result, "trials", ()) or ():
        summary = getattr(trial, "summary", None)
        if summary is not None and getattr(summary, "window_metrics", None):
            return True
    return False


def render_summary(result: object, config: object | None = None) -> str:
    if not has_projection_tables(result):
        return PROJECTION_REQUIRED
    buffer = StringIO()
    console = Console(file=buffer, width=140, force_terminal=False, color_system=None)
    print_console_report(result, config, console=console)
    return buffer.getvalue()
