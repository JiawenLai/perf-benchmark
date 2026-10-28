"""Arm GuideLLM completion coordination for this interpreter only.

Python imports sitecustomize from PYTHONPATH at startup. The adapter sets
PERF_BENCHMARK_GUIDELLM_COMPLETION on the GuideLLM process alone. An install
failure is written to the trace; it is not a successful collect.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time


if os.environ.get("PERF_BENCHMARK_GUIDELLM_COMPLETION") == "1":
    try:
        runners = Path(__file__).resolve().parents[1]
        if str(runners) not in sys.path:
            sys.path.insert(0, str(runners))
        from guidellm_completion import install_runtime_coordination

        install_runtime_coordination()
    except Exception as exc:
        raw = os.environ.get("PERF_BENCHMARK_GUIDELLM_COMPLETION_TRACE")
        if raw:
            path = Path(raw)
            path.parent.mkdir(parents=True, exist_ok=True)
            row = {
                "seq": 0,
                "mono_ns": time.monotonic_ns(),
                "thread": "sitecustomize",
                "event": "coordination_install_failed",
                "error_type": type(exc).__name__,
            }
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
