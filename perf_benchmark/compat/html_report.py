"""Compatibility alias for the results HTML reporter."""

import sys as _sys

from perf_benchmark.results.reporting import html as _implementation

_sys.modules[__name__] = _implementation
