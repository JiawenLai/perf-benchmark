"""Compatibility alias for :mod:`perf_benchmark.application.orchestration`."""

import sys as _sys

from perf_benchmark.application import orchestration as _implementation

_sys.modules[__name__] = _implementation
