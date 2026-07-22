"""Result presentation adapters.

Reporters consume persisted result facts and never participate in benchmark
execution.  Keeping them together makes the read-only/reporting boundary
explicit while allowing the legacy top-level imports to remain available.
"""

from .console import run_with_console
from .html import render_trial_html

__all__ = ["render_trial_html", "run_with_console"]
