from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from perf_benchmark.config.models import (
    DatasetConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    LegacyClientLanesConfig,
    OutputConfig,
    QualityConfig,
    RequestRateConfig,
    SamplingConfigModel,
    TargetConfig,
)


_SECTIONS = {
    "target": TargetConfig,
    "dataset": DatasetConfig,
    "sampling": SamplingConfigModel,
    "quality": QualityConfig,
    "output": OutputConfig,
}


def export_schema() -> str:
    common = {name: _model_schema(model) for name, model in _SECTIONS.items()}
    dynamic = {
        **deepcopy(common),
        "workload": {
            "oneOf": [
                _model_schema(model)
                for model in (
                    FixedConcurrencyConfig,
                    RequestRateConfig,
                    HistoricalReplayConfig,
                    FixedActiveSessionsConfig,
                )
            ]
        },
    }
    multi_turn = {
        **deepcopy(common),
        "workload": _model_schema(LegacyClientLanesConfig),
    }
    return json.dumps(
        {
            "version": "2.0",
            "description": "perf-benchmark typed effective configuration schema",
            "modes": {"dynamic": dynamic, "multi_turn": multi_turn},
            "enums": {
                "test_mode": ["dynamic", "multi_turn"],
                "conversation_sampling": ["round_robin", "random"],
            },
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


def get_field_info(schema: dict, mode: str, section: str, field_name: str) -> dict | None:
    try:
        section_schema = schema["modes"][mode][section]
    except (KeyError, TypeError):
        return None
    if "oneOf" in section_schema:
        return None
    value = section_schema.get("properties", {}).get(field_name)
    if not isinstance(value, dict):
        return None
    result = dict(value)
    result["required"] = field_name in section_schema.get("required", ())
    return result


def get_all_fields(schema: dict, mode: str) -> list[dict]:
    try:
        sections = schema["modes"][mode]
    except (KeyError, TypeError):
        return []
    fields = []
    for section, section_schema in sections.items():
        variants = section_schema.get("oneOf", (section_schema,))
        for variant in variants:
            for name, value in variant.get("properties", {}).items():
                fields.append(
                    {
                        "section": section,
                        "name": name,
                        "type": value.get("type", "object"),
                        "default": value.get("default"),
                        "description": value.get("description", ""),
                        "enum": value.get("enum"),
                        "required": name in variant.get("required", ()),
                    }
                )
    return fields


def _model_schema(model) -> dict:
    schema = model.model_json_schema()
    schema.pop("title", None)
    for value in schema.get("properties", {}).values():
        value.pop("title", None)
    return schema
