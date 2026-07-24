from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from perf_benchmark.core.plugins import PluginRegistry


ReaderFactory = Callable[[object], object]


@dataclass(frozen=True, slots=True)
class AdapterComponents:
    normalizer: object
    wrap_reader: Callable[[object], object] | None = None


AdapterFactory = Callable[[object, object], AdapterComponents]
BuilderFactory = Callable[[object], object]

READERS = PluginRegistry[ReaderFactory]("dataset-reader")
ADAPTERS = PluginRegistry[AdapterFactory]("record-adapter")
BUILDERS = PluginRegistry[BuilderFactory]("workload-builder")
TRANSFORMS = PluginRegistry("dataset-transform")

_BUILTINS_LOADED = False


def reader_plugin(
    name: str,
    *,
    version: str = "1",
    capabilities: dict[str, object] | None = None,
):
    return READERS.register(
        name,
        version=version,
        capabilities=capabilities,
    )


def adapter_plugin(
    name: str,
    *,
    version: str = "1",
    input_kinds: tuple[str, ...] = ("chat",),
    unit_kinds: tuple[str, ...] = ("independent",),
    tokenizer: bool = False,
    shared_prefix: bool = False,
    required_context: str | None = None,
):
    return ADAPTERS.register(
        name,
        version=version,
        capabilities={
            "input_kinds": input_kinds,
            "unit_kinds": unit_kinds,
            "tokenizer": tokenizer,
            "shared_prefix": shared_prefix,
            "required_context": required_context,
        },
    )


def builder_plugin(
    name: str,
    *,
    version: str = "1",
    unit_kind: str,
):
    return BUILDERS.register(
        name,
        version=version,
        capabilities={"unit_kind": unit_kind},
    )


def load_builtin_dataset_plugins() -> None:
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    from perf_benchmark.datasets import builtin_plugins  # noqa: F401

    _BUILTINS_LOADED = True
