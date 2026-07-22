"""Compatibility alias for the dataset statistics command."""

import sys as _sys

from perf_benchmark.cli.commands import dataset_stats as _implementation

_sys.modules[__name__] = _implementation
