"""Load a Benchmark Definition for the TUI Host without rewriting the YAML file."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.loader import load_definition_document
from perf_benchmark.config.models import EffectiveConfig
from perf_benchmark.results.quality_config import ObservationExpositionConfig
from perf_benchmark.tui.chrome import LaunchOptions

TUI_EXPOSITION_HOST = "127.0.0.1"
TUI_EXPOSITION_PORT = 9108


@dataclass(frozen=True, slots=True)
class LoadedDefinition:
    config: EffectiveConfig
    plan_text: str
    source_path: str | None
    document: dict[str, Any]


def parse_composer_perf_benchmark(raw: str) -> LaunchOptions:
    import shlex

    from perf_benchmark.cli.direct_config import split_direct_cli_argv

    body = raw.strip()
    prefix = "/perf-benchmark"
    if not body.casefold().startswith(prefix):
        raise ValueError("not a /perf-benchmark command")
    rest = body[len(prefix) :].strip()
    argv = shlex.split(rest, posix=True) if rest else []
    remaining, tokens = split_direct_cli_argv(argv)
    parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    parser.add_argument("--config")
    parser.add_argument("--set", action="append", default=[])
    parsed, unknown = parser.parse_known_args(remaining)
    if unknown:
        raise ValueError(f"unknown arguments: {' '.join(unknown)}")
    return LaunchOptions(
        config=parsed.config,
        sets=tuple(parsed.set or ()),
        direct_tokens=tokens,
    )


def overlay_observation_exposition(config: EffectiveConfig) -> EffectiveConfig:
    """Process-local Observation Exposition overlay. Does not rewrite the Case file."""

    if config.quality.observation_exposition is not None:
        return config
    quality = config.quality.model_copy(
        update={
            "observation_exposition": ObservationExpositionConfig(
                host=TUI_EXPOSITION_HOST,
                port=TUI_EXPOSITION_PORT,
            )
        }
    )
    overlaid = config.model_copy(update={"quality": quality})
    overlaid.attach_plugin_provenance(config.plugin_set, config.contract_bindings)
    return overlaid


def dump_definition_yaml(document: dict[str, Any]) -> str:
    return yaml.safe_dump(_plain_yaml(document), sort_keys=False, allow_unicode=True)


def write_observation_exposition(
    document: dict[str, Any], *, host: str, port: int
) -> None:
    """Persist a user-chosen Observation Exposition onto the in-memory Definition."""

    benchmark = document.setdefault("benchmark", {})
    if not isinstance(benchmark, dict):
        raise ValueError("benchmark must be a mapping")
    quality = benchmark.setdefault("quality", {})
    if not isinstance(quality, dict):
        raise ValueError("benchmark.quality must be a mapping")
    quality["observation_exposition"] = {"host": host, "port": int(port)}


def load_tui_definition(
    path: str | Path | None,
    sets: Sequence[str] = (),
    direct_tokens: Sequence[str] = (),
) -> LoadedDefinition:
    from perf_benchmark.cli.direct_config import parse_direct_cli_tokens

    overlays = parse_direct_cli_tokens(direct_tokens) if direct_tokens else []
    data = load_definition_document(path, overrides=sets, direct_overrides=overlays)
    config = compile_mapping(data)
    document = deepcopy(data)
    return LoadedDefinition(
        config=config,
        plan_text=dump_definition_yaml(document),
        source_path=str(path) if path is not None else None,
        document=document,
    )


def lifecycle_cues(config: EffectiveConfig) -> tuple[tuple[str, str], ...]:
    dataset_path = config.dataset.path if config.dataset.path is not None else "(generated)"
    return (
        ("模型服务探活", f"{config.target.base_url} · model={config.target.model or '(empty)'}"),
        ("加载数据集", f"path={dataset_path}"),
        ("转换 / 规范化", f"profile={config.dataset.profile or '(none)'}"),
        ("物化 workload", f"{config.trials.kind}"),
        ("打开 Fact Store", f"{config.results.database}"),
    )


def _plain_yaml(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _plain_yaml(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_yaml(child) for child in value]
    return value
