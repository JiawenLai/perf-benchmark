"""Ticket 06 — Benchmark Definition is the sole public composition authority."""

from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.application.composition.assembly import create_run_snapshot
from perf_benchmark.config.benchmark_definition import (
    _DELIVERY_KIND_BY_PLUGIN,
    _delivery_kind,
    compile_mapping,
)
from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog


PRIVATE_POLICY_PLUGIN_NAMES = frozenset(
    {
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
        "retry-policy",
        "warmup-planner",
        "trial-planner",
        "workload-controller",
    }
)


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def _definition(tmp_path: Path) -> dict[str, object]:
    return {
        "benchmark": {
            "seed": 11,
            "fact_store": {"database": str(tmp_path / "facts.sqlite")},
        },
        "activations": [
            {
                "name": "dataset",
                "plugin": "openai-messages-dataset",
                "config": {"path": str(tmp_path / "data.jsonl")},
            },
            {"name": "selection", "plugin": "selection"},
            {
                "name": "workload",
                "plugin": "fixed-concurrency",
                "config": {
                    "concurrency": 1,
                    "measured_candidates_count": 1,
                },
            },
            {
                "name": "target",
                "plugin": "openai-chat",
                "config": {"base_url": "http://127.0.0.1:8000"},
            },
            {"name": "console", "plugin": "console-reporter", "config": {}},
        ],
    }


def test_private_policy_plugin_names_are_not_installable() -> None:
    installed = {item["plugin"] for item in _catalog().installed()}
    assert installed.isdisjoint(PRIVATE_POLICY_PLUGIN_NAMES)


@pytest.mark.parametrize("contract", ("dataset", "workload", "protocol", "selection"))
def test_missing_required_contract_fails_explicitly(tmp_path: Path, contract: str) -> None:
    data = _definition(tmp_path)
    if contract == "protocol":
        data["activations"] = [
            item for item in data["activations"] if item["name"] != "target"
        ]
    else:
        data["activations"] = [
            item for item in data["activations"] if item["name"] != contract
        ]
    with pytest.raises(ValueError, match=rf"{contract}.*requires 1\.\.1 provider"):
        compile_mapping(data)


def _write_minimal_definition(path: Path) -> Path:
    path.write_text(
        """
benchmark:
  fact_store:
    database: facts.sqlite
activations:
  - name: dataset
    plugin: openai-messages-dataset
    config:
      path: data.jsonl
  - name: selection
    plugin: selection
  - name: workload
    plugin: fixed-concurrency
    config:
      concurrency: 1
      measured_candidates_count: 1
  - name: target
    plugin: openai-chat
    config:
      base_url: http://127.0.0.1:8000
""",
        encoding="utf-8",
    )
    return path


def test_set_cannot_create_a_new_activation_index(tmp_path: Path) -> None:
    path = _write_minimal_definition(tmp_path / "definition.yaml")
    with pytest.raises(ValueError, match="override path has no Activation index"):
        load_effective_config(
            path,
            overrides=("activations.4.config.concurrency=1",),
        )


def test_set_cannot_replace_activation_plugin(tmp_path: Path) -> None:
    path = _write_minimal_definition(tmp_path / "definition.yaml")
    with pytest.raises(ValueError, match="cannot create, select, or replace a Plugin"):
        load_effective_config(
            path,
            overrides=("activations.0.plugin=field-map-dataset",),
        )
    # Activation display name may be edited; Plugin identity may not.
    config = load_effective_config(
        path,
        overrides=("activations.2.name=renamed-workload",),
    )
    workload = next(item for item in config.plugin_set if "workload" in item["provides"])
    assert workload["name"] == "renamed-workload"
    assert workload["plugin"] == "fixed-concurrency"


def test_delivery_kind_uses_explicit_plugin_map() -> None:
    assert _DELIVERY_KIND_BY_PLUGIN == {
        "console-reporter": "console",
        "html-exporter": "html",
        "csv-exporter": "csv",
        "requests-csv-exporter": "requests-csv",
        "xlsx-exporter": "xlsx",
        "mysql-result-sink": "mysql",
    }
    assert _delivery_kind("console-reporter") == "console"
    assert _delivery_kind("requests-csv-exporter") == "requests-csv"
    with pytest.raises(ValueError, match="unknown Delivery Plugin"):
        _delivery_kind("acme-custom-exporter")


def test_run_snapshot_provenance_uses_plugin_set_not_private_fragments(
    tmp_path: Path,
) -> None:
    config = compile_mapping(_definition(tmp_path))
    profile = resolve_profile_binding(
        config.dataset.profile,
        config.dataset.profile_settings,
    )
    snapshot = create_run_snapshot(
        config,
        profile_binding=profile,
        input_kind=profile.definition.capabilities.input_kinds[0],
    )

    assert snapshot.plugin_set
    assert [item["name"] for item in snapshot.plugin_set] == [
        "dataset",
        "selection",
        "workload",
        "target",
        "console",
    ]
    private = PRIVATE_POLICY_PLUGIN_NAMES | {
        "dataset-reader",
        "record-normalizer",
        "workload-builder",
    }
    assert private.isdisjoint(item["plugin"] for item in snapshot.plugin_set)
    assert private.isdisjoint(
        item.get("slot") for item in snapshot.plugin_graph.manifest()
    )
