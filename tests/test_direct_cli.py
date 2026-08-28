"""Contract-path Direct CLI overlays on `perf-benchmark run`."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

import perf_benchmark.cli.runtime as cli
from perf_benchmark.cli.direct_config import direct_config_overrides, split_direct_cli_argv
from perf_benchmark.config.loader import load_effective_config


def _write_minimal_definition(path: Path, extra_activations: str = "") -> Path:
    path.write_text(
        f"""
benchmark:
  seed: 11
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
{extra_activations}
""",
        encoding="utf-8",
    )
    return path


def _overlays(*flags: str) -> list[tuple[str, object]]:
    _, tokens = split_direct_cli_argv(["run", *flags])
    return direct_config_overrides(argparse.Namespace(direct_cli_tokens=tokens))


def test_workload_concurrency_beats_set_beats_yaml(tmp_path: Path) -> None:
    path = _write_minimal_definition(tmp_path / "definition.yaml")

    yaml_only = load_effective_config(path)
    assert yaml_only.trials.concurrencies == (1,)

    set_overlay = load_effective_config(
        path,
        overrides=("activations.2.config.concurrency=8",),
    )
    assert set_overlay.trials.concurrencies == (8,)

    direct = load_effective_config(
        path,
        overrides=("activations.2.config.concurrency=8",),
        direct_overrides=_overlays("--workload.concurrency=32"),
    )
    assert direct.trials.concurrencies == (32,)


def test_dataset_plugin_changes_identity_set_plugin_still_fails(tmp_path: Path) -> None:
    path = _write_minimal_definition(tmp_path / "definition.yaml")

    config = load_effective_config(
        path,
        direct_overrides=_overlays("--dataset-plugin=openai-completions-dataset"),
    )
    dataset = next(item for item in config.plugin_set if "dataset" in item["provides"])
    assert dataset["plugin"] == "openai-completions-dataset"

    with pytest.raises(ValueError, match="cannot create, select, or replace a Plugin"):
        load_effective_config(
            path,
            overrides=("activations.0.plugin=openai-completions-dataset",),
        )


def test_activation_name_overlays_html_exporter_output(tmp_path: Path) -> None:
    path = _write_minimal_definition(
        tmp_path / "definition.yaml",
        extra_activations="""
  - name: html
    plugin: html-exporter
    config:
      output: old.html
""",
    )
    config = load_effective_config(
        path,
        direct_overrides=_overlays("--activation.html.output=overlay.html"),
    )
    html = next(item for item in config.results.exporters if item.kind == "html")
    assert html.output == tmp_path / "overlay.html"


def test_yaml_literal_nested_overlay(tmp_path: Path) -> None:
    path = _write_minimal_definition(tmp_path / "definition.yaml")
    config = load_effective_config(
        path,
        direct_overrides=_overlays("--protocol.extra-headers={X-Trace: bench}"),
    )
    assert config.target.extra_headers == {"X-Trace": "bench"}


def test_no_yaml_required_contract_flags_compile(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    config = load_effective_config(
        None,
        direct_overrides=_overlays(
            "--dataset-plugin=openai-messages-dataset",
            "--dataset.path=data.jsonl",
            "--workload-plugin=fixed-concurrency",
            "--workload.concurrency=4",
            "--workload.measured-candidates-count=2",
            "--protocol-plugin=openai-chat",
            "--protocol.base-url=http://127.0.0.1:8000",
            "--benchmark.fact-store.database=facts.sqlite",
        ),
    )
    assert config.seed == 2024
    assert config.trials.concurrencies == (4,)
    assert config.trials.measured_candidates_count.count == 2
    assert config.target.base_url == "http://127.0.0.1:8000"
    assert config.dataset.path == tmp_path / "data.jsonl"
    names = {item["name"]: item["plugin"] for item in config.plugin_set}
    assert names["dataset"] == "openai-messages-dataset"
    assert names["selection"] == "selection"
    assert names["workload"] == "fixed-concurrency"
    assert names["protocol"] == "openai-chat"


def test_missing_protocol_fails_like_incomplete_definition(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="protocol"):
        load_effective_config(
            None,
            direct_overrides=_overlays(
                "--dataset-plugin=openai-messages-dataset",
                "--dataset.path=data.jsonl",
                "--workload-plugin=fixed-concurrency",
                "--workload.concurrency=1",
                "--workload.measured-candidates-count=1",
                "--benchmark.fact-store.database=facts.sqlite",
            ),
        )


def test_dataset_profile_is_rejected(capsys) -> None:
    assert cli.main(["run", "--dataset-profile=openai-messages"]) == 2
    assert "dataset-profile" in capsys.readouterr().err


def test_help_config_still_works_with_direct_cli_splitter(capsys) -> None:
    assert cli.main(["run", "--help-config"]) == 0
    output = capsys.readouterr().out
    assert "benchmark.fact_store.database" in output
    assert "openai-messages-dataset" in output


def test_direct_cli_does_not_invent_plugin_without_explicit_identity(tmp_path: Path) -> None:
    path = _write_minimal_definition(tmp_path / "definition.yaml")
    with pytest.raises(ValueError, match="--dataset-plugin"):
        load_effective_config(
            None,
            direct_overrides=_overlays("--dataset.path=data.jsonl"),
        )
    config = load_effective_config(
        path,
        direct_overrides=_overlays("--dataset.path=other.jsonl"),
    )
    assert Path(config.dataset.path).name == "other.jsonl"


def test_comma_separated_concurrency_is_rejected(tmp_path: Path) -> None:
    path = _write_minimal_definition(tmp_path / "definition.yaml")
    with pytest.raises(ValueError, match="concurrency"):
        load_effective_config(
            path,
            direct_overrides=_overlays("--workload.concurrency=8,16,32"),
        )
    assert cli.main(["run", "--concurrency", "8,16,32"]) == 2
