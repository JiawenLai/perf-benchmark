"""CLI adapter for the Textual Run Host."""

from __future__ import annotations

from pathlib import Path


def run_tui_command(args) -> int:
    from perf_benchmark.application.tui_dashboard import run_tui

    run_tui(state_dir=Path(args.state_dir), config=args.config)
    return 0
