from pathlib import Path

import pytest

from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.benchmark_definition import BenchmarkDefinition, compile_mapping


def _definition(tmp_path: Path) -> dict[str, object]:
    return {
        "benchmark": {
            "seed": 17,
            "selection": {"minimum_input_tokens": 2},
            "fact_store": {"database": str(tmp_path / "facts.sqlite")},
        },
        "activations": [
            {
                "name": "dataset",
                "plugin": "builtin/jsonl-dataset",
                "config": {
                    "path": str(tmp_path / "data.jsonl"),
                    "profile": "openai-messages",
                },
            },
            {
                "name": "workload",
                "plugin": "builtin/fixed-concurrency",
                "config": {
                    "concurrency": 4,
                    "measured_candidates_count": 8,
                    "max_duration": "2s",
                },
            },
            {
                "name": "target",
                "plugin": "builtin/openai-chat",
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


def test_definition_requires_executable_plugin_factories(tmp_path: Path, monkeypatch) -> None:
    from perf_benchmark import benchmark_definition

    original = benchmark_definition.IndependentPluginCatalog.activate

    def activate(catalog, raw, **kwargs):
        activation = original(catalog, raw, **kwargs)
        return activation.__class__(
            activation.name,
            activation.plugin,
            activation.version,
            activation.scope,
            activation.config,
            activation.criticality,
            activation.provides,
            lambda _config: None,
        )

    monkeypatch.setattr(benchmark_definition.IndependentPluginCatalog, "activate", activate)
    with pytest.raises(ValueError, match="factory returned no executable"):
        compile_mapping(_definition(tmp_path))


@pytest.mark.parametrize(
    ("plugin", "config", "expected_kind"),
    (
        (
            "builtin/fixed-active-sessions",
            {
                "active_sessions": 2,
                "max_in_flight_requests": 4,
                "think_time": {"kind": "zero"},
            },
            "fixed-active-sessions",
        ),
        (
            "builtin/session-request-rate",
            {
                "request_rate": 3,
                "max_active_sessions": 2,
                "max_in_flight_requests": 4,
                "think_time": {"kind": "zero"},
                "session_admission": {
                    "kind": "weighted-ready-vs-new",
                    "ready_weight": 1,
                    "new_session_weight": 1,
                },
            },
            "session-request-rate",
        ),
    ),
)
def test_session_workload_activation_compiles_all_session_controls(
    tmp_path: Path, plugin: str, config: dict[str, object], expected_kind: str
) -> None:
    data = _definition(tmp_path)
    data["activations"][1] = {
        "name": "workload",
        "plugin": plugin,
        "config": {"measured_candidates_count": 2, **config},
    }
    compiled = compile_mapping(data)
    assert compiled.trials.kind == expected_kind


def test_activation_names_are_unique(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["activations"] = [*data["activations"], data["activations"][0]]
    with pytest.raises(ValueError, match="activation names must be unique"):
        BenchmarkDefinition.model_validate(data)


def test_contract_provider_does_not_depend_on_activation_name(tmp_path: Path) -> None:
    data = _definition(tmp_path)
    data["activations"][0]["name"] = "corpus-a"
    data["activations"][1]["name"] = "load-plan"
    data["activations"][2]["name"] = "primary-api"

    config = compile_mapping(data)

    assert [item["name"] for item in config.plugin_set] == [
        "corpus-a",
        "load-plan",
        "primary-api",
    ]
    assert {item["contract"] for item in config.contract_bindings} == {
        "dataset",
        "workload",
        "protocol",
    }


def test_legacy_plugin_shaped_config_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="legacy plugin-shaped configuration"):
        compile_mapping({"target": {}, "results": {"database": str(tmp_path / "facts.sqlite")}})


def test_yaml_loader_accepts_only_the_new_definition(tmp_path: Path) -> None:
    path = tmp_path / "definition.yaml"
    path.write_text(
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
  - name: target
    plugin: builtin/openai-chat
    config:
      base_url: http://127.0.0.1:8000
""",
        encoding="utf-8",
    )
    config = load_effective_config(path)
    assert config.results.database == tmp_path / "facts.sqlite"
