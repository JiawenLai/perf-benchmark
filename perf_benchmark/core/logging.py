from __future__ import annotations

import logging
import sys
from typing import Any


def configure_logging(value: Any) -> None:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise TypeError("logging must be an object")
    level_name = str(value.get("level", "INFO")).upper()
    level = getattr(logging, level_name, None)
    if not isinstance(level, int):
        raise ValueError(f"unknown logging level: {level_name}")
    stream_name = str(value.get("stream", "stderr"))
    if stream_name not in {"stdout", "stderr"}:
        raise ValueError("logging.stream must be stdout or stderr")
    root = logging.getLogger("perf_benchmark")
    root.setLevel(level)
    root.propagate = False
    for current in list(root.handlers):
        if getattr(current, "_perf_benchmark", False):
            root.removeHandler(current)
            current.close()
    handler = logging.StreamHandler(sys.stdout if stream_name == "stdout" else sys.stderr)
    setattr(handler, "_perf_benchmark", True)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.addHandler(handler)


__all__ = ["configure_logging"]
