from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from perf_benchmark.core.plugins import PluginRegistry


ReaderFactory = Callable[[object], object]


@dataclass(frozen=True, slots=True)
class NormalizerComponents:
    normalizer: object
    wrap_reader: Callable[[object], object] | None = None


NormalizerFactory = Callable[[object, object], NormalizerComponents]
BuilderFactory = Callable[[object], object]

READERS = PluginRegistry[ReaderFactory]("dataset-reader")
NORMALIZERS = PluginRegistry[NormalizerFactory]("record-normalizer")
BUILDERS = PluginRegistry[BuilderFactory]("workload-builder")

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


def normalizer_plugin(
    name: str,
    *,
    version: str = "1",
    input_kinds: tuple[str, ...] = ("chat",),
    unit_kinds: tuple[str, ...] = ("independent",),
    tokenizer: bool = False,
    shared_prefix: bool = False,
    required_context: str | None = None,
    media_kinds: tuple[str, ...] = (),
    allows_record_filtering: bool = False,
):
    return NORMALIZERS.register(
        name,
        version=version,
        capabilities={
            "contract": "arrow-record-batch-v1",
            "input_kinds": input_kinds,
            "unit_kinds": unit_kinds,
            "tokenizer": tokenizer,
            "shared_prefix": shared_prefix,
            "required_context": required_context,
            "media_kinds": media_kinds,
            "allows_record_filtering": allows_record_filtering,
            "unexpected_error_policy": "terminal",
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
