from pathlib import Path

import pytest

from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.loader import load_effective_config


def test_legacy_public_composition_is_rejected_before_provider_resolution(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="legacy plugin-shaped configuration is retired"):
        compile_mapping(
            {
                "target": {"base_url": "http://unused"},
                "dataset": {"path": str(tmp_path / "missing.jsonl")},
                "trials": {},
                "results": {"database": str(tmp_path / "facts.sqlite")},
            }
        )


def test_definition_requires_exactly_one_provider_per_core_contract(tmp_path: Path) -> None:
    base = {
        "benchmark": {"fact_store": {"database": str(tmp_path / "facts.sqlite")}},
        "activations": [
            {
                "name": "dataset",
                "plugin": "builtin/jsonl-dataset",
                "config": {"path": str(tmp_path / "data.jsonl"), "profile": "openai-messages"},
            },
            {
                "name": "workload",
                "plugin": "builtin/fixed-concurrency",
                "config": {"concurrency": 1, "measured_candidates_count": 1},
            },
        ],
    }
    with pytest.raises(ValueError, match="'protocol'.*got 0"):
        compile_mapping(base)

    base["activations"].append(
        {
            "name": "protocol-a",
            "plugin": "builtin/openai-chat",
            "config": {"base_url": "http://a"},
        }
    )
    base["activations"].append(
        {
            "name": "protocol-b",
            "plugin": "builtin/openai-chat",
            "config": {"base_url": "http://b"},
        }
    )
    with pytest.raises(ValueError, match="'protocol'.*got 2"):
        compile_mapping(base)


def test_loader_normalizes_only_definition_owned_paths(tmp_path: Path) -> None:
    dataset = tmp_path / "data.jsonl"
    dataset.write_text("", encoding="utf-8")
    config_path = tmp_path / "benchmark.yaml"
    config_path.write_text(
        """
benchmark:
  fact_store:
    database: facts.sqlite
activations:
  - name: dataset
    plugin: builtin/jsonl-dataset
    config:
      path: data.jsonl
      profile: openai-messages
  - name: workload
    plugin: builtin/fixed-concurrency
    config:
      concurrency: 1
      measured_candidates_count: 1
  - name: selection
    plugin: builtin/selection
  - name: protocol
    plugin: builtin/openai-chat
    config:
      base_url: http://unused
""",
        encoding="utf-8",
    )

    config = load_effective_config(config_path)
    assert config.dataset.path == dataset
    assert config.results.database == tmp_path / "facts.sqlite"
