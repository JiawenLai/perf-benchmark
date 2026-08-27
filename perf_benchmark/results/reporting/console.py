"""Compatibility shim: console layout lives in console-reporter Plugin."""

from perf_benchmark.plugins.delivery.console_reporter.render import (
    _print_persisted_facts,
    print_console_report,
)

__all__ = ["_print_persisted_facts", "print_console_report"]
