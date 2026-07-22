"""Public compatibility alias for :mod:`perf_benchmark.cli.entrypoint`."""

import sys as _sys

from perf_benchmark.cli import entrypoint as _implementation

_sys.modules[__name__] = _implementation
