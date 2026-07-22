from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.config.models import EffectiveConfig


def export_schema() -> str:
    return json.dumps(
        {
            "version": "3.0",
            "description": "perf-benchmark canonical effective configuration schema",
            "config": EffectiveConfig.model_json_schema(),
        },
        indent=2,
        ensure_ascii=False,
    )


def write_schema(content: str, destination: str | Path) -> None:
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
