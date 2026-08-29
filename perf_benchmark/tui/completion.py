"""Composer Tab completion for slash commands and contract-path Direct CLI."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Union, get_args, get_origin

from pydantic import BaseModel

from perf_benchmark.config.direct_cli import CONTRACT_SLOTS
from perf_benchmark.plugins.host.catalog import frozen_catalog

SLASH_SKILLS: tuple[tuple[str, str], ...] = (
    ("/perf-benchmark", "compile Definition via Direct CLI"),
    ("/run", "start Headless Run Service"),
    ("/edit", "re-enter Catalog-guided config"),
    ("/save", "write in-memory Definition YAML"),
    ("/back", "reverse one guided step"),
    ("/new", "reset this round"),
    ("/abort", "cancel preparing or running"),
    ("/help", "what these commands do"),
)
SLASH_COMMANDS = tuple(cmd for cmd, _meaning in SLASH_SKILLS)
SLASH_ARG_COMMANDS = frozenset({"/perf-benchmark", "/save"})

IDENTITY_FLAGS = (
    "--dataset-plugin",
    "--workload-plugin",
    "--protocol-plugin",
)
CONTRACT_ROOTS = (
    "--benchmark.",
    "--dataset.",
    "--workload.",
    "--protocol.",
    "--selection.",
    "--activation.",
)
CHASSIS_FLAGS = (
    "--benchmark.seed",
    "--benchmark.fact-store.database",
)
_PERF = "/perf-benchmark"
_MAX_SCHEMA_DEPTH = 3


def hyphen_path(path: str) -> str:
    return path.replace("_", "-")


def schema_field_paths(model: type[BaseModel], *, prefix: str = "", depth: int = 0) -> tuple[str, ...]:
    if depth > _MAX_SCHEMA_DEPTH:
        return ()
    paths: list[str] = []
    for name, info in model.model_fields.items():
        dotted = f"{prefix}.{name}" if prefix else name
        paths.append(dotted)
        nested = _model_type(info.annotation)
        if nested is not None:
            paths.extend(schema_field_paths(nested, prefix=dotted, depth=depth + 1))
    return tuple(paths)


def direct_cli_completion_flags(config: object | None = None) -> tuple[str, ...]:
    flags = list(IDENTITY_FLAGS)
    flags.extend(CHASSIS_FLAGS)
    flags.extend(CONTRACT_ROOTS)
    selected = _selected_contract_plugins(config)
    catalog = frozen_catalog()
    for contract, plugin in selected.items():
        descriptor = catalog.resolve(plugin)
        schema = descriptor.config_schema
        if not isinstance(schema, type) or not issubclass(schema, BaseModel):
            continue
        for path in schema_field_paths(schema):
            flags.append(f"--{hyphen_path(f'{contract}.{path}')}")
    for item in _plugin_set(config):
        name = str(item.get("name") or "")
        plugin = str(item.get("plugin") or "")
        if not name or not plugin:
            continue
        flags.append(f"--activation.{hyphen_path(name)}.plugin")
        descriptor = catalog.resolve(plugin)
        schema = descriptor.config_schema
        if not isinstance(schema, type) or not issubclass(schema, BaseModel):
            continue
        for path in schema_field_paths(schema):
            flags.append(f"--activation.{hyphen_path(name)}.{hyphen_path(path)}")
    return tuple(dict.fromkeys(flags))


def composer_slash_command(raw: str) -> str | None:
    """Canonical built-in if `raw` is a command; None for values such as Unix paths.

    ``/save FILE`` and ``/perf-benchmark …`` keep arguments. ``/Users/me/data.jsonl``
    is not a command: only exact skills and those two argument forms match.
    """

    text = raw.strip()
    if not text.startswith("/"):
        return None
    folded = text.casefold()
    if folded == "/perf-benchmark" or folded.startswith("/perf-benchmark "):
        return "/perf-benchmark"
    if folded == "/save" or folded.startswith("/save "):
        return "/save"
    for cmd in SLASH_COMMANDS:
        if folded == cmd.casefold():
            return cmd
    return None


def slash_skills_matching(value: str) -> tuple[tuple[str, str], ...]:
    if not value.startswith("/") or " " in value:
        return ()
    if value == "/":
        return SLASH_SKILLS
    folded = value.casefold()
    return tuple(
        item for item in SLASH_SKILLS if item[0].casefold().startswith(folded)
    )


def slash_completions(value: str) -> list[str]:
    if value and not value.startswith("/"):
        return []
    folded = value.casefold()
    if value in {"", "/"}:
        return list(SLASH_COMMANDS)
    return [cmd for cmd in SLASH_COMMANDS if cmd.casefold().startswith(folded)]


def composer_completion_lines(value: str, flags: Sequence[str] = ()) -> list[str]:
    if value.startswith(_PERF) and (
        len(value) == len(_PERF) or value[len(_PERF) :].startswith(" ")
    ):
        return _direct_cli_lines(value, flags)
    if value.startswith("/"):
        return slash_completions(value)
    if value.startswith("--"):
        return _matching_flags(value, flags)
    return []


def _direct_cli_lines(value: str, flags: Sequence[str]) -> list[str]:
    rest = value[len(_PERF) :]
    if rest == "":
        return [_PERF]
    if rest.strip() == "":
        return [f"{_PERF} {flag}" for flag in flags]
    if rest.endswith(" "):
        return [f"{value.rstrip()} {flag}" for flag in flags]
    head, token = value.rsplit(None, 1)
    if not token.startswith("-"):
        return []
    return [f"{head} {flag}" for flag in _matching_flags(token, flags)]


def _matching_flags(token: str, flags: Sequence[str]) -> list[str]:
    folded = token.casefold()
    return [flag for flag in flags if flag.casefold().startswith(folded)]


def _plugin_set(config: object | None) -> Sequence[Mapping[str, Any]]:
    items = getattr(config, "plugin_set", ()) or ()
    return tuple(item for item in items if isinstance(item, Mapping))


def _selected_contract_plugins(config: object | None) -> dict[str, str]:
    selected: dict[str, str] = {}
    for item in _plugin_set(config):
        plugin = str(item.get("plugin") or "")
        provides = item.get("provides") or ()
        for contract in provides:
            name = str(contract)
            if name in CONTRACT_SLOTS and name not in selected and plugin:
                selected[name] = plugin
    return selected


def _model_type(annotation: object) -> type[BaseModel] | None:
    origin = get_origin(annotation)
    if origin is Union:
        for arg in get_args(annotation):
            found = _model_type(arg)
            if found is not None:
                return found
        return None
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None
