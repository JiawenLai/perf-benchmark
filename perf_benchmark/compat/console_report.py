"""Compatibility alias for the results console reporter."""

import sys as _sys

from perf_benchmark.results.reporting import console as _implementation

_sys.modules[__name__] = _implementation
