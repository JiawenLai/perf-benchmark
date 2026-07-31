from __future__ import annotations

import argparse
from typing import Any

from perf_benchmark.config import EffectiveConfig
from perf_benchmark.config.loader import parse_config_value

_COMMON_ALIASES = {
    "metadata.cpu": ("--cpu",),
    "metadata.gpu": ("--gpu",),
    "metadata.gpu_count": ("--gpu-count",),
    "metadata.replica_count": ("--replica-count",),
    "metadata.engine_params": ("--engine-params",),
    "metadata.engine": ("--engine",),
    "metadata.software_info": ("--software-info",),
    "metadata.hardware_info": ("--hardware-info",),
    "target.base_url": ("--base-url",),
    "target.model": ("--model",),
    "target.protocol.kind": ("--protocol",),
    "target.protocol.endpoint": ("--endpoint",),
    "target.api_key": ("--api-key",),
    "target.protocol.stream": ("--stream",),
    "target.protocol.timeout_s": ("--timeout-s",),
    "dataset.work_dir": ("--work-dir",),
    "workload.concurrency": ("--concurrency",),
    "workload.request_rate": ("--request-rate",),
    "workload.max_in_flight_requests": ("--max-in-flight-requests",),
    "workload.duration_s": ("--duration-s",),
    "results.database": ("--result-db",),
}
_DIRECT_DEST_TO_PATH: dict[str, str] = {}


def add_direct_config_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group(
        "direct configuration",
        "Every option maps to the same field in the TOML/Pydantic configuration. "
        "Direct options override --set, which overrides --config.",
    )
    for path, schema in config_argument_schemas().items():
        if path == "metadata":
            continue
        canonical = "--" + path.replace("_", "-").replace(".", "-")
        options = list(dict.fromkeys((canonical, *_COMMON_ALIASES.get(path, ()))))
        dest = "config__" + path.replace(".", "__")
        previous = _DIRECT_DEST_TO_PATH.setdefault(dest, path)
        if previous != path:
            raise RuntimeError(f"direct CLI destination collision: {previous!r} and {path!r}")
        default = schema.get("default", argparse.SUPPRESS)
        suffix = f" (default from model: {default!r})" if default is not argparse.SUPPRESS else ""
        group.add_argument(
            *options,
            dest=dest,
            default=argparse.SUPPRESS,
            type=parse_config_value,
            metavar="VALUE",
            help=f"sets {path}{suffix}",
        )


def direct_config_overrides(args: argparse.Namespace) -> list[tuple[str, Any]]:
    values: list[tuple[str, Any]] = []
    for group in args.metadata:
        for item in group:
            if "=" not in item:
                raise ValueError(f"metadata must be KEY=VALUE: {item!r}")
            key, raw_value = item.split("=", 1)
            if not key:
                raise ValueError(f"metadata key is empty: {item!r}")
            values.append((f"metadata.{key}", parse_config_value(raw_value)))
    parsed = vars(args)
    values.extend(
        (path, parsed[dest]) for dest, path in _DIRECT_DEST_TO_PATH.items() if dest in parsed
    )
    return values


def direct_config_defaults(
    *, config_path: str | None, overrides: list[str], direct: list[tuple[str, Any]]
) -> list[tuple[str, Any]]:
    """Add defaults that belong only to the no-TOML direct CLI interface."""

    if config_path is not None:
        return direct
    configured_paths = {path for path, _value in direct}
    configured_paths.update(
        expression.split("=", 1)[0] for expression in overrides if "=" in expression
    )
    if "dataset.adapter.kind" not in configured_paths:
        return [("dataset.adapter.kind", "openai-messages"), *direct]
    return direct


def config_argument_schemas() -> dict[str, dict[str, Any]]:
    schema = EffectiveConfig.model_json_schema()
    definitions = schema.get("$defs", {})
    result: dict[str, dict[str, Any]] = {}

    def visit(node: dict[str, Any], prefix: str, seen: set[tuple[str, str]]) -> None:
        reference = node.get("$ref")
        if reference is not None:
            marker = (reference, prefix)
            if marker in seen:
                return
            seen.add(marker)
            visit(definitions[reference.rsplit("/", 1)[-1]], prefix, seen)
            return
        for keyword in ("anyOf", "oneOf", "allOf"):
            for option in node.get(keyword, ()):
                if isinstance(option, dict):
                    visit(option, prefix, seen.copy())
        for name, child in node.get("properties", {}).items():
            path = f"{prefix}.{name}" if prefix else name
            result.setdefault(path, child)
            if isinstance(child, dict):
                visit(child, path, seen.copy())

    visit(schema, "", set())
    return dict(sorted(result.items(), key=lambda item: (item[0].count("."), item[0])))
