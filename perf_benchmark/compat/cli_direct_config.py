"""Compatibility alias for :mod:`perf_benchmark.cli.direct_config`."""

import sys as _sys

from perf_benchmark.cli import direct_config as _implementation

_sys.modules[__name__] = _implementation
