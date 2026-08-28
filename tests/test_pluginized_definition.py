from pathlib import Path
from dataclasses import replace

import pytest

from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.config.benchmark_definition import BenchmarkDefinition, compile_mapping
from perf_benchmark.config.models import DatasetConfig
from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.host.contracts import ProtocolProvider, WorkloadCompilation
from perf_benchmark.plugins.dataset.openai_messages.plugin import (
    DESCRIPTOR as MESSAGES_DESCRIPTOR,
)
from perf_benchmark.plugins.protocol.openai_chat.plugin import DESCRIPTOR as CHAT_DESCRIPTOR
from perf_benchmark.plugins.selection.default.plugin import DESCRIPTOR as SELECTION_DESCRIPTOR
from perf_benchmark.plugins.workload.fixed_concurrency.plugin import (
    DESCRIPTOR as FIXED_DESCRIPTOR,
)


def _definition(tmp_path: Path) -> dict[str, object]:
    return {
        "benchmark": {
            "seed": 17,
            "fact_store": {"database": str(tmp_path / "facts.sqlite")},
        },
        "activations": [
            {
                "name": "dataset",
                "plugin": "openai-messages-dataset",
                "config": {
                    "path": str(tmp_path / "data.jsonl"),
                },
            },
            {
                "name": "selection",
                "plugin": "selection",
                "config": {"minimum_input_tokens": 2},
            },
            {
                "name": "workload",
                "plugin": "fixed-concurrency",
                "config": {
                    "concurrency": 4,
                    "measured_candidates_count": 8,
                    "max_duration": "2s",
                },
            },
            {
                "name": "target",
                "plugin": "openai-chat",
                "config": {
                    "base_url": "http://127.0.0.1:8000",
                    "model": "model-a",
                    "timeout_s": 30,
                },
            },
        ],
    }


def test_new_definition_compiles_to_typed_chassis_config(tmp_path: Path) -> None:
    config = compile_mapping(_definition(tmp_path))

    assert config.seed == 17
    assert config.dataset.path == tmp_path / "data.jsonl"
    assert config.dataset.work_dir == tmp_path / "prepared"
    assert config.trials.concurrencies == (4,)
    assert config.trials.measured_candidates_count.count == 8
    assert config.target.protocol.kind == "openai-chat"
    assert config.target.protocol.timeout_s == 30
    assert config.results.database == tmp_path / "facts.sqlite"


def test_fixed_concurrency_list_compiles_to_sweep_points(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["activations"][2]["config"]["concurrency"] = [1, 2, 4]
    config = compile_mapping(data)
    assert config.trials.concurrencies == (1, 2, 4)


def test_fixed_concurrency_list_must_be_unique(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["activations"][2]["config"]["concurrency"] = [1, 1]
    with pytest.raises(ValueError, match="unique"):
        compile_mapping(data)


def test_activation_names_are_unique(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["activations"] = [*data["activations"], data["activations"][0]]
    with pytest.raises(ValueError, match="activation names must be unique"):
        BenchmarkDefinition.model_validate(data)


def test_definition_requires_explicit_selection_activation(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["activations"] = [
        item for item in data["activations"] if item["plugin"] != "selection"
    ]
    with pytest.raises(ValueError, match="selection.*requires 1..1 provider"):
        compile_mapping(data)


def test_chassis_selection_fallback_is_removed(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["benchmark"]["selection"] = {}
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        BenchmarkDefinition.model_validate(data)


def test_contract_provider_does_not_depend_on_activation_name(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["activations"][0]["name"] = "corpus-a"
    data["activations"][1]["name"] = "selection-plan"
    data["activations"][2]["name"] = "load-plan"
    data["activations"][3]["name"] = "primary-api"

    config = compile_mapping(data)

    assert [item["name"] for item in config.plugin_set] == [
        "corpus-a",
        "selection-plan",
        "load-plan",
        "primary-api",
    ]
    assert {item["contract"] for item in config.contract_bindings} == {
        "dataset",
        "selection",
        "workload",
        "protocol",
    }


def test_compiler_uses_contract_factories_instead_of_plugin_name_tails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def discover(catalog: IndependentPluginCatalog) -> None:
        catalog.contract("dataset", "1", DatasetConfig)
        catalog.contract("workload", "1", WorkloadCompilation)
        catalog.contract("protocol", "1", ProtocolProvider)
        catalog.register(replace(MESSAGES_DESCRIPTOR, plugin="acme/corpus-v9"))
        catalog.register(SELECTION_DESCRIPTOR)
        catalog.register(replace(FIXED_DESCRIPTOR, plugin="acme/closed-load-v9"))
        catalog.register(replace(CHAT_DESCRIPTOR, plugin="acme/chat-wire-v9"))

    monkeypatch.setattr(IndependentPluginCatalog, "discover_entry_points", discover)
    data = _definition(tmp_path)
    data["activations"][0]["plugin"] = "acme/corpus-v9"
    data["activations"][2]["plugin"] = "acme/closed-load-v9"
    data["activations"][3]["plugin"] = "acme/chat-wire-v9"

    config = compile_mapping(data)

    assert config.dataset.format is None
    assert config.dataset.profile == "openai-messages"
    assert config.trials.kind == "closed-loop"
    assert config.target.protocol.kind == "openai-chat"


def test_yaml_loader_accepts_only_the_new_definition(tmp_path: Path) -> None:
    path = tmp_path / "definition.yaml"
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
  - name: workload
    plugin: fixed-concurrency
    config:
      concurrency: 1
      measured_candidates_count: 1
  - name: selection
    plugin: selection
  - name: target
    plugin: openai-chat
    config:
      base_url: http://127.0.0.1:8000
""",
        encoding="utf-8",
    )
    config = load_effective_config(path)
    assert config.results.database == tmp_path / "facts.sqlite"


def test_activation_tokenizer_path_resolves_relative_to_definition(tmp_path: Path) -> None:
    tokenizer_dir = tmp_path / "qwen3-5"
    tokenizer_dir.mkdir()
    path = tmp_path / "definition.yaml"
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
      tokenizer:
        path: qwen3-5
        source_provider: bundled
  - name: workload
    plugin: fixed-concurrency
    config:
      concurrency: 1
      measured_candidates_count: 1
  - name: selection
    plugin: selection
  - name: target
    plugin: openai-chat
    config:
      base_url: http://127.0.0.1:8000
""",
        encoding="utf-8",
    )
    config = load_effective_config(path)
    assert config.dataset.tokenizer.path == tokenizer_dir
    assert config.dataset.tokenizer.source_provider == "bundled"
