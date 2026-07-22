"""Compatibility alias for the results synchronization command."""

import sys as _sys

from perf_benchmark.cli.commands import sync as _implementation

_sys.modules[__name__] = _implementation
