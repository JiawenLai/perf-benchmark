"""Compatibility alias for the canonical run-plan command."""

import sys as _sys

from perf_benchmark.cli.commands import run_plan as _implementation

_sys.modules[__name__] = _implementation
