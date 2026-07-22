"""Result presentation adapters.

Reporters consume persisted result facts and never participate in benchmark
execution.  Keeping them together makes the read-only/reporting boundary
explicit while allowing the legacy top-level imports to remain available.
"""

from .html import render_trial_html


def run_with_console(config, runner):
    """Backward-compatible lazy facade for the CLI-owned console runner."""
    from perf_benchmark.cli.commands.run_console import run_with_console as _run_with_console

    return _run_with_console(config, runner)


__all__ = ["render_trial_html", "run_with_console"]
