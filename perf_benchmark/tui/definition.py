"""Load a Benchmark Definition for the TUI Host without rewriting the YAML file."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from perf_benchmark.config import load_effective_config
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


def load_tui_definition(
    path: str | Path | None,
    sets: Sequence[str] = (),
    direct_tokens: Sequence[str] = (),
) -> LoadedDefinition:
    from perf_benchmark.cli.direct_config import parse_direct_cli_tokens

    overlays = parse_direct_cli_tokens(direct_tokens) if direct_tokens else []
    config = load_effective_config(path, overrides=sets, direct_overrides=overlays)
    if path is not None:
        plan = _plan_text(Path(path), sets)
        if direct_tokens:
            plan = plan.rstrip() + "\n# Direct CLI\n" + "\n".join(direct_tokens) + "\n"
    else:
        plan = _plan_from_effective(config)
    return LoadedDefinition(
        config=config,
        plan_text=plan,
        source_path=str(path) if path is not None else None,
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


def _plan_from_effective(config: EffectiveConfig) -> str:
    lines = [
        f"seed: {config.seed}",
        f"database: {config.results.database}",
    ]
    for item in config.plugin_set:
        lines.append(f"{item['name']}: plugin={item['plugin']}")
    return "\n".join(lines) + "\n"


def _plan_text(path: Path, sets: Sequence[str]) -> str:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    if loaded is None:
        doc: dict[str, Any] = {}
    elif isinstance(loaded, dict):
        doc = loaded
    else:
        raise ValueError("configuration root must be a YAML mapping")
    for assignment in sets:
        _apply_set(doc, assignment)
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)


def _apply_set(doc: dict[str, Any], assignment: str) -> None:
    if "=" not in assignment:
        raise ValueError(f"override must be path=value: {assignment!r}")
    path, raw = assignment.split("=", 1)
    keys = [item for item in path.split(".") if item]
    if not keys:
        raise ValueError(f"override path is empty: {assignment!r}")
    value = yaml.safe_load(raw)
    cursor: Any = doc
    for key in keys[:-1]:
        cursor = cursor[int(key)] if key.isdigit() else cursor[key]
    last = keys[-1]
    if last.isdigit():
        cursor[int(last)] = value
    else:
        cursor[last] = value
