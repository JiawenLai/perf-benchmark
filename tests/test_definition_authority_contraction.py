"""Ticket 06 — Benchmark Definition is the sole public composition authority."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path

import pytest

from perf_benchmark.application.components import create_run_snapshot
from perf_benchmark.cli.direct_config import direct_config_overrides
from perf_benchmark.config.benchmark_definition import (
    _DELIVERY_KIND_BY_PLUGIN,
    _delivery_kind,
    compile_mapping,
)
from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
import perf_benchmark.plugins as plugins_pkg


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


def test_no_installed_package_path() -> None:
    assert importlib.util.find_spec("perf_benchmark.plugins.installed") is None
    root = Path(plugins_pkg.__file__).resolve().parent
    assert not (root / "installed").exists()
    assert not (root / "installed").is_dir()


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


def test_direct_config_overrides_cannot_invent_plugins() -> None:
    assert direct_config_overrides(argparse.Namespace()) == []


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


def test_cli_web_headless_share_composition_root() -> None:
    """CLI, Web, and headless compile through one Definition composition root.

    Behavioral host convergence is covered by ``tests/test_run_host_convergence.py``.
    """
    import perf_benchmark.application.web_dashboard as web_dashboard
    import perf_benchmark.cli.runtime as cli_runtime
    import perf_benchmark.cli.web_worker as web_worker
    from perf_benchmark.config.benchmark_definition import compile_mapping as root_compile
    from perf_benchmark.config.loader import load_effective_config as root_load

    assert cli_runtime.load_effective_config is root_load
    assert web_dashboard.compile_mapping is root_compile
    assert web_worker.compile_mapping is root_compile
    # load_effective_config is the CLI/headless YAML entry; it always ends in compile_mapping.
    import inspect

    source = inspect.getsource(root_load)
    assert "return compile_mapping(data)" in source
    assert root_compile.__module__ == "perf_benchmark.config.benchmark_definition"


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
