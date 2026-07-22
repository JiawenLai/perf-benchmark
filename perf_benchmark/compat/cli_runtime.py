"""Compatibility alias for :mod:`perf_benchmark.cli.runtime`.

The implementation lives under the CLI boundary; this module remains so
existing integrations importing the pre-refactor path continue to work.
"""

import sys as _sys

from perf_benchmark.cli import runtime as _implementation

_sys.modules[__name__] = _implementation
