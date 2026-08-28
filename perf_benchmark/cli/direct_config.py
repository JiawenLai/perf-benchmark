from __future__ import annotations

import argparse
from collections.abc import Sequence
from typing import Any

from perf_benchmark.config.benchmark_definition import BenchmarkDefinition
from perf_benchmark.config.loader import parse_config_value
from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog

_DIRECT_ROOTS = frozenset(
    {"benchmark", "dataset", "workload", "protocol", "selection", "activation"}
)
_PLUGIN_FLAGS = frozenset({"dataset-plugin", "workload-plugin", "protocol-plugin"})
_REJECTED_FLAGS = {
    "dataset-profile": (
        "--dataset-profile is not Direct CLI; "
        "Dataset Compatibility Profile is bound by Dataset Plugin identity"
    ),
    "concurrency": (
        "--concurrency is not Direct CLI; use --workload.concurrency with a single integer"
    ),
}


def add_direct_config_arguments(parser: argparse.ArgumentParser) -> None:
    del parser


def split_direct_cli_argv(argv: Sequence[str]) -> tuple[list[str], tuple[str, ...]]:
    remaining: list[str] = []
    tokens: list[str] = []
    index = 0
    values = list(argv)
    while index < len(values):
        item = values[index]
        flag = item.split("=", 1)[0]
        name = _flag_name(flag)
        rejected = _REJECTED_FLAGS.get(name)
        if rejected is not None:
            raise ValueError(rejected)
        if _is_direct_cli_flag(name):
            if "=" in item:
                tokens.append(item)
                index += 1
                continue
            if index + 1 >= len(values) or values[index + 1].startswith("-"):
                raise ValueError(f"Direct CLI flag requires a value: {flag}")
            tokens.append(f"{item}={values[index + 1]}")
            index += 2
            continue
        remaining.append(item)
        index += 1
    return remaining, tuple(tokens)


def direct_config_overrides(args: argparse.Namespace) -> list[tuple[str, Any]]:
    tokens = getattr(args, "direct_cli_tokens", None)
    if not tokens:
        return []
    return parse_direct_cli_tokens(tokens)


def parse_direct_cli_tokens(tokens: Sequence[str]) -> list[tuple[str, Any]]:
    overlays: list[tuple[str, Any]] = []
    for token in tokens:
        if not token.startswith("--") or "=" not in token:
            raise ValueError(f"invalid Direct CLI token: {token!r}")
        raw_path, raw_value = token[2:].split("=", 1)
        path = raw_path if raw_path in _PLUGIN_FLAGS else _canonical_direct_path(raw_path)
        overlays.append((path, parse_config_value(raw_value)))
    return overlays


def _flag_name(flag: str) -> str:
    if not flag.startswith("--"):
        return ""
    return flag[2:]


def _is_direct_cli_flag(name: str) -> bool:
    if name in _PLUGIN_FLAGS:
        return True
    root, separator, rest = name.partition(".")
    return bool(separator) and bool(rest) and root in _DIRECT_ROOTS


def _canonical_direct_path(raw_path: str) -> str:
    return ".".join(segment.replace("-", "_") for segment in raw_path.split(".") if segment)


def render_config_help(section: str | None = None) -> str:
    section = (section or "").strip().rstrip(".")
    schemas = config_argument_schemas()
    if section and not any(path == section or path.startswith(f"{section}.") for path in schemas):
        raise ValueError(f"unknown configuration section: {section}")
    lines = ["Benchmark Definition fields (use canonical paths with --set PATH=VALUE):"]
    if not section:
        lines = [
            "Direct CLI contract paths (YAML literals; not a per-leaf flag catalog):",
            "  --benchmark.seed --benchmark.fact-store.database",
            "  --dataset.path --workload.concurrency --protocol.base-url --selection.minimum-input-tokens",
            "  --activation.<name>.<field> --dataset-plugin --workload-plugin --protocol-plugin",
            "Advanced index overlay: --set PATH=VALUE",
            *lines,
        ]
    for path, schema in schemas.items():
        if section and path != section and not path.startswith(f"{section}."):
            continue
        if schema.get("properties") or path in {"metadata", "target", "dataset", "results"}:
            continue
        default = schema.get(
            "default", "required" if schema.get("x-required") else "model default"
        )
        type_name = _schema_type(schema)
        constraints = _schema_constraints(schema)
        lines.append(f"  {path}: {type_name}; default: {default!r}{constraints}")
    if not section or section == "activations":
        lines.extend(
            (
                "Cancellation contract (inside a workload Activation config):",
                "  cancel: omitted disables policy; {} is invalid; no probability field",
                "  cancel.chunk: bounded integer Distribution; streaming Output Chunk capability required",
                "  cancel.time: bounded duration Distribution; units are ns/us/ms/s/m",
                "  cancel.chunk and cancel.time may be combined; first satisfied threshold cancels",
                "  retry: Logical Request policy; cancelled Attempts retry only when its reasons allow",
                "  retry and cancellation apply to warmup and every Attempt; retries resample thresholds",
            )
        )
        catalog = IndependentPluginCatalog()
        catalog.discover_entry_points()
        catalog.freeze()
        lines.append("Installed Plugins (set activations[].plugin and its matching config):")
        for item in catalog.installed():
            lines.append(
                f"  {item['plugin']}: scope={item['scope']}; "
                f"provides={', '.join(item['provides'])}; schema={item['config_schema']}"
            )
    return "\n".join(lines)


def config_argument_schemas() -> dict[str, dict[str, Any]]:
    schema = BenchmarkDefinition.model_json_schema()
    definitions = schema.get("$defs", {})
    result: dict[str, dict[str, Any]] = {}

    def resolved(node: dict[str, Any]) -> dict[str, Any]:
        reference = node.get("$ref")
        return definitions[reference.rsplit("/", 1)[-1]] if reference else node

    def visit(node: dict[str, Any], prefix: str) -> None:
        node = resolved(node)
        for name, child in node.get("properties", {}).items():
            path = f"{prefix}.{name}" if prefix else name
            child = {**resolved(child), "x-required": name in node.get("required", ())}
            result[path] = child
            visit(child, path)

    visit(schema, "")
    return dict(sorted(result.items(), key=lambda item: (item[0].count("."), item[0])))


def _schema_type(schema: dict[str, Any]) -> str:
    if "enum" in schema:
        return " | ".join(map(str, schema["enum"]))
    if "const" in schema:
        return str(schema["const"])
    if "type" in schema:
        return str(schema["type"])
    variants = schema.get("anyOf") or schema.get("oneOf") or ()
    names = [
        item.get("type")
        or item.get("$ref", "").rsplit("/", 1)[-1]
        or _schema_type(item)
        for item in variants
        if isinstance(item, dict)
    ]
    return " | ".join(filter(None, names)) or "object"


def _schema_constraints(schema: dict[str, Any]) -> str:
    values = []
    for key in ("minimum", "exclusiveMinimum", "maximum", "exclusiveMaximum", "pattern"):
        if key in schema:
            values.append(f"{key}={schema[key]!r}")
    return "" if not values else "; " + ", ".join(values)
