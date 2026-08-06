from __future__ import annotations

import argparse
from typing import Any

from perf_benchmark.config import EffectiveConfig
from perf_benchmark.config.loader import parse_config_value


DIRECT_OPTIONS = (
    ("target.base_url", "--base-url", False),
    ("target.model", "--model", False),
    ("target.protocol.kind", "--protocol", False),
    ("target.protocol.endpoint", "--endpoint", False),
    ("target.protocol.stream", "--stream", True),
    ("target.protocol.timeout_s", "--timeout-s", False),
    ("dataset.path", "--dataset-path", False),
    ("dataset.reader.kind", "--dataset-reader", False),
    ("dataset.adapter.kind", "--dataset-adapter", False),
    ("dataset.builder.kind", "--dataset-builder", False),
    ("dataset.work_dir", "--work-dir", False),
    ("dataset.shared_prefix", "--shared-prefix", True),
    ("workload.kind", "--workload-kind", False),
    ("workload.concurrency", "--concurrency", False),
    ("workload.request_rate", "--request-rate", False),
    ("workload.max_in_flight_requests", "--max-in-flight-requests", False),
    ("workload.duration_s", "--duration-s", False),
    ("results.database", "--result-db", False),
    ("metadata.cpu", "--cpu", False),
    ("metadata.gpu", "--gpu", False),
    ("metadata.gpu_count", "--gpu-count", False),
    ("metadata.replica_count", "--replica-count", False),
    ("metadata.engine", "--engine", False),
    ("metadata.engine_params", "--engine-params", False),
)

_DEST_TO_PATH = {
    "config__" + path.replace(".", "__"): path for path, _flag, _boolean in DIRECT_OPTIONS
}
_PATH_TO_FLAG = {path: flag for path, flag, _boolean in DIRECT_OPTIONS}
_MISSING = object()


def add_direct_config_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group(
        "common Benchmark Case fields",
        "Direct values override --set values and the TOML Benchmark Case.",
    )
    for path, flag, boolean in DIRECT_OPTIONS:
        dest = "config__" + path.replace(".", "__")
        values: dict[str, Any] = {"dest": dest, "default": argparse.SUPPRESS}
        if boolean:
            values["action"] = argparse.BooleanOptionalAction
        else:
            values.update(type=parse_config_value, metavar="VALUE")
        group.add_argument(flag, help=f"set {path}", **values)


def direct_config_overrides(args: argparse.Namespace) -> list[tuple[str, Any]]:
    values: list[tuple[str, Any]] = []
    for group in getattr(args, "metadata", ()):
        for item in group:
            if "=" not in item:
                raise ValueError(f"metadata must be KEY=VALUE: {item!r}")
            key, raw_value = item.split("=", 1)
            if not key:
                raise ValueError(f"metadata key is empty: {item!r}")
            values.append((f"metadata.{key}", parse_config_value(raw_value)))
    parsed = vars(args)
    values.extend(
        (path, parsed[dest]) for dest, path in _DEST_TO_PATH.items() if dest in parsed
    )
    return values


def direct_config_defaults(
    *, config_path: str | None, overrides: list[str], direct: list[tuple[str, Any]]
) -> list[tuple[str, Any]]:
    if config_path is not None:
        return direct
    configured_paths = {path for path, _value in direct}
    configured_paths.update(
        expression.split("=", 1)[0] for expression in overrides if "=" in expression
    )
    if "dataset.adapter.kind" not in configured_paths:
        return [("dataset.adapter.kind", "openai-messages"), *direct]
    return direct


def render_config_help(section: str | None = None) -> str:
    section = (section or "").strip().rstrip(".")
    schemas = config_argument_schemas()
    if section and not any(path == section or path.startswith(f"{section}.") for path in schemas):
        raise ValueError(f"unknown configuration section: {section}")
    lines = ["Benchmark Case fields (use canonical paths with --set PATH=VALUE):"]
    for path, schema in schemas.items():
        if section and path != section and not path.startswith(f"{section}."):
            continue
        if schema.get("properties") or path in {"metadata", "target", "dataset", "results"}:
            continue
        if schema.get("x-variant-default"):
            default = "variant-specific"
        elif schema.get("x-required-any") and schema.get("x-conditional"):
            default = "required for matching variant"
        else:
            default = schema.get(
                "default", "required" if schema.get("x-required") else "model default"
            )
        type_name = _schema_type(schema)
        direct = ""
        if flag := _PATH_TO_FLAG.get(path):
            direct = f"; direct: {flag}"
        constraints = _schema_constraints(schema)
        lines.append(f"  {path}: {type_name}; default: {default!r}{constraints}{direct}")
    return "\n".join(lines)


def config_argument_schemas() -> dict[str, dict[str, Any]]:
    schema = EffectiveConfig.model_json_schema()
    definitions = schema.get("$defs", {})
    result: dict[str, dict[str, Any]] = {}

    def visit(
        node: dict[str, Any],
        prefix: str,
        seen: set[tuple[str, str]],
        conditional: bool = False,
    ) -> None:
        reference = node.get("$ref")
        if reference is not None:
            marker = (reference, prefix)
            if marker in seen:
                return
            seen.add(marker)
            visit(definitions[reference.rsplit("/", 1)[-1]], prefix, seen, conditional)
            return
        for keyword in ("anyOf", "oneOf", "allOf"):
            options = node.get(keyword, ())
            for option in options:
                if isinstance(option, dict):
                    visit(option, prefix, seen.copy(), conditional or len(options) > 1)
        for name, child in node.get("properties", {}).items():
            path = f"{prefix}.{name}" if prefix else name
            child = {
                **child,
                "x-required": name in node.get("required", ()),
                "x-required-any": name in node.get("required", ()),
                "x-conditional": conditional,
            }
            result[path] = _merge_schema(result.get(path), child)
            if isinstance(child, dict):
                visit(child, path, seen.copy(), conditional)

    visit(schema, "", set())
    for path, node in result.items():
        if reference := node.get("$ref"):
            result[path] = _merge_schema(
                node, definitions[reference.rsplit("/", 1)[-1]]
            )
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


def _merge_schema(
    current: dict[str, Any] | None, incoming: dict[str, Any]
) -> dict[str, Any]:
    if current is None:
        return incoming
    merged = {**current, **incoming}
    values = []
    for item in (current, incoming):
        values.extend(item.get("enum", ()))
        if "const" in item:
            values.append(item["const"])
    if values:
        merged["enum"] = list(dict.fromkeys(values))
        merged.pop("const", None)
    if "x-conditional" in incoming and current.get(
        "default", _MISSING
    ) != incoming.get("default", _MISSING):
        merged.pop("default", None)
        merged["x-variant-default"] = True
    merged["x-required"] = (
        current.get("x-required", False) and incoming.get("x-required", False)
        if "x-required" in incoming
        else current.get("x-required", False)
    )
    merged["x-required-any"] = current.get("x-required-any", False) or incoming.get(
        "x-required-any", False
    )
    merged["x-conditional"] = current.get("x-conditional", False) or incoming.get(
        "x-conditional", False
    )
    return merged


def _schema_constraints(schema: dict[str, Any]) -> str:
    values = []
    for key in ("minimum", "exclusiveMinimum", "maximum", "exclusiveMaximum", "pattern"):
        if key in schema:
            values.append(f"{key}={schema[key]!r}")
    return "" if not values else "; " + ", ".join(values)
