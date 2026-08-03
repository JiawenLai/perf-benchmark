from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.cli import main
from perf_benchmark.config.schema_export import export_schema


def test_config_schema_exports_canonical_effective_config() -> None:
    schema = json.loads(export_schema())
    assert schema["version"] == "3.0"
    config = schema["config"]
    properties = config["properties"]
    assert set(properties) == {
        "metadata",
        "target",
        "dataset",
        "selection",
        "workload",
        "trials",
        "warmup",
        "quality",
        "results",
    }
    assert {"sampling", "sweep", "output"}.isdisjoint(properties)
    metadata = config["$defs"]["MetadataConfig"]
    assert metadata["additionalProperties"] is False
    assert set(metadata["properties"]) == {
        "cpu",
        "gpu",
        "gpu_count",
        "replica_count",
        "engine_params",
        "engine",
        "software_info",
        "hardware_info",
    }
    quality = config["$defs"]["QualityConfig"]["properties"]
    assert set(quality) >= {
        "goodput",
        "sweep_guard",
        "capacity",
        "sweep_guard_logic",
        "capacity_logic",
    }
    sweep = config["$defs"]["SweepTrialPlannerPluginConfig"]["properties"]
    assert set(sweep) >= {
        "kind",
        "mode",
        "concurrencies",
        "length_pairs",
        "search_method",
        "concurrency_tolerance",
        "threshold_tolerance_pct",
        "repetitions",
        "repetition_allocation",
    }
    target = config["$defs"]["TargetConfig"]["properties"]
    dataset = config["$defs"]["DatasetConfig"]["properties"]
    selection = config["$defs"]["SelectionConfigModel"]["properties"]
    results = config["$defs"]["ResultsConfig"]["properties"]
    context = config["$defs"]["AppendActualOutputContextConfig"]["properties"]
    assert {"reader", "adapter", "transforms", "builder"} <= set(dataset)
    assert "server_diagnostics" in target
    assert {"selectors", "orderer", "measured_count", "measured_allocation"} <= set(
        selection
    )
    assert {"database", "reporters", "exporters", "sinks"} <= set(results)
    assert "prefetch_mb" in dataset and "prefetch_bytes" not in dataset
    assert "max_mb" in context and "max_bytes" not in context
    assert dataset["prefetch_mb"]["title"] == "Prefetch MB"
    assert context["max_mb"]["title"] == "Max MB"


def test_schema_cli_writes_atomic_json_artifact(tmp_path: Path) -> None:
    output = tmp_path / "config-schema.json"
    assert main(["schema", "--output", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["version"] == "3.0"
    assert not output.with_suffix(".json.tmp").exists()
