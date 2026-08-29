from pathlib import Path
from dataclasses import replace

import pytest

from perf_benchmark.config.loader import load_benchmark
from perf_benchmark.config.benchmark_definition import (
    BenchmarkCompilation,
    BenchmarkDefinition,
    compile_mapping,
)
from perf_benchmark.plugins.host.registry import PluginRegistry
from perf_benchmark.plugins.dataset.openai_messages.plugin import (
    SPEC as MESSAGES_SPEC,
)
from perf_benchmark.plugins.protocol.openai_chat.plugin import SPEC as CHAT_SPEC
from perf_benchmark.plugins.selection.default.plugin import SPEC as SELECTION_SPEC
from perf_benchmark.plugins.workload.fixed_concurrency.plugin import (
    SPEC as FIXED_SPEC,
)


def _definition(tmp_path: Path) -> dict[str, object]:
    return {
        "benchmark": {
            "seed": 17,
            "fact_store": {"database": str(tmp_path / "facts.sqlite")},
        },
        "plugins": [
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


def test_definition_compiles_to_chassis_and_plugin_instances(tmp_path: Path) -> None:
    compiled = compile_mapping(_definition(tmp_path))

    assert isinstance(compiled, BenchmarkCompilation)
    assert compiled.chassis.seed == 17
    assert compiled.dataset.config.path == tmp_path / "data.jsonl"
    assert compiled.dataset.config.work_dir == tmp_path / "prepared"
    assert compiled.workload.trials.concurrencies == (4,)
    assert compiled.workload.trials.measured_candidates_count.count == 8
    assert compiled.protocol.target.protocol.kind == "openai-chat"
    assert compiled.protocol.target.protocol.timeout_s == 30
    assert compiled.chassis.fact_store.database == tmp_path / "facts.sqlite"
    assert [item.provider for item in compiled.instances] == [
        compiled.dataset,
        compiled.selection,
        compiled.workload,
        compiled.protocol,
    ]
    assert not any(name.startswith("_") and "provider" in name for name in dir(compiled))


def test_fixed_concurrency_list_compiles_to_sweep_points(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["plugins"][2]["config"]["concurrency"] = [1, 2, 4]
    config = compile_mapping(data)
    assert config.workload.trials.concurrencies == (1, 2, 4)


def test_fixed_concurrency_list_must_be_unique(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["plugins"][2]["config"]["concurrency"] = [1, 1]
    with pytest.raises(ValueError, match="unique"):
        compile_mapping(data)


def test_activation_names_are_unique(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["plugins"] = [*data["plugins"], data["plugins"][0]]
    with pytest.raises(ValueError, match="plugin names must be unique"):
        BenchmarkDefinition.model_validate(data)


def test_definition_requires_explicit_selection_activation(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["plugins"] = [item for item in data["plugins"] if item["plugin"] != "selection"]
    with pytest.raises(ValueError, match="exactly one 'selection' plugin"):
        compile_mapping(data)


def test_chassis_selection_fallback_is_removed(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["benchmark"]["selection"] = {}
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        BenchmarkDefinition.model_validate(data)


def test_contract_provider_does_not_depend_on_activation_name(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["plugins"][0]["name"] = "corpus-a"
    data["plugins"][1]["name"] = "selection-plan"
    data["plugins"][2]["name"] = "load-plan"
    data["plugins"][3]["name"] = "primary-api"

    config = compile_mapping(data)

    assert [item.name for item in config.instances] == [
        "corpus-a",
        "selection-plan",
        "load-plan",
        "primary-api",
    ]
    assert {item.kind for item in config.instances} == {
        "dataset",
        "selection",
        "workload",
        "protocol",
    }


def test_compiler_uses_contract_factories_instead_of_plugin_name_tails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def discover(catalog: PluginRegistry) -> None:
        catalog.register(replace(MESSAGES_SPEC, name="acme/corpus-v9"))
        catalog.register(SELECTION_SPEC)
        catalog.register(replace(FIXED_SPEC, name="acme/closed-load-v9"))
        catalog.register(replace(CHAT_SPEC, name="acme/chat-wire-v9"))

    monkeypatch.setattr(PluginRegistry, "discover", discover)
    data = _definition(tmp_path)
    data["plugins"][0]["plugin"] = "acme/corpus-v9"
    data["plugins"][2]["plugin"] = "acme/closed-load-v9"
    data["plugins"][3]["plugin"] = "acme/chat-wire-v9"

    config = compile_mapping(data)

    assert config.dataset.config.format is None
    assert config.dataset.capabilities is not None
    assert config.dataset.create_normalizer is not None
    assert config.workload.trials.kind == "closed-loop"
    assert config.protocol.target.protocol.kind == "openai-chat"


def test_yaml_loader_accepts_only_the_new_definition(tmp_path: Path) -> None:
    path = tmp_path / "definition.yaml"
    path.write_text(
        """
benchmark:
  fact_store:
    database: facts.sqlite
plugins:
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
    config = load_benchmark(path)
    assert config.chassis.fact_store.database == tmp_path / "facts.sqlite"


def test_activation_tokenizer_path_resolves_relative_to_definition(tmp_path: Path) -> None:
    tokenizer_dir = tmp_path / "qwen3-5"
    tokenizer_dir.mkdir()
    path = tmp_path / "definition.yaml"
    path.write_text(
        """
benchmark:
  fact_store:
    database: facts.sqlite
plugins:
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
    config = load_benchmark(path)
    assert config.dataset.config.tokenizer.path == tokenizer_dir
    assert config.dataset.config.tokenizer.source_provider == "bundled"
