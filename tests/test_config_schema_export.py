from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.cli import main
from perf_benchmark.config.schema_export import (
    export_schema,
    get_all_fields,
    get_field_info,
)


def test_config_schema_exports_current_typed_modes() -> None:
    schema = json.loads(export_schema())

    assert schema["version"] == "2.0"
    assert set(schema["modes"]) == {"dynamic", "multi_turn"}
    assert set(schema["modes"]["dynamic"]) == {
        "target",
        "dataset",
        "sampling",
        "workload",
        "quality",
        "output",
    }
    dynamic_kinds = {
        item["properties"]["kind"]["const"]
        for item in schema["modes"]["dynamic"]["workload"]["oneOf"]
    }
    assert dynamic_kinds == {
        "fixed-concurrency",
        "request-rate",
        "historical-replay",
        "fixed-active-sessions",
    }
    assert (
        schema["modes"]["multi_turn"]["workload"]["properties"]["kind"]["const"]
        == "legacy-client-lanes"
    )
    assert schema["enums"]["conversation_sampling"] == [
        "round_robin",
        "random",
    ]


def test_schema_field_helpers_preserve_frontend_lookup_contract() -> None:
    schema = json.loads(export_schema())

    base_url = get_field_info(schema, "dynamic", "target", "base_url")
    fields = get_all_fields(schema, "multi_turn")

    assert base_url["type"] == "string"
    assert base_url["required"] is True
    assert {field["name"] for field in fields if field["section"] == "workload"} >= {
        "clients",
        "per_client_request_rate",
    }


def test_schema_cli_writes_atomic_json_artifact(tmp_path: Path) -> None:
    output = tmp_path / "config-schema.json"

    assert main(["schema", "--output", str(output)]) == 0

    assert json.loads(output.read_text(encoding="utf-8"))["version"] == "2.0"
    assert not output.with_suffix(".json.tmp").exists()
