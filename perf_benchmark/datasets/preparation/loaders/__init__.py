"""Dataset Loading facade: discover Loader Plugins and auto-dispatch by locator."""

from __future__ import annotations

from collections.abc import Iterator
import logging
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders.contract import LoaderContext
from perf_benchmark.datasets.preparation.loaders.support import (
    DatasetLoadingPlan,
    DatasetProvenance,
    LoaderError,
    _allows_provider_advance,
    _parse_remote_locator,
)
from perf_benchmark.corpus.normalization import InputBatch
from perf_benchmark.plugins.host.dataset_aliases import dataset_profile_used_as_locator
from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec, plugin_registry
from perf_benchmark.datasets.path_index import iter_disk_sorted_files


_LOG = logging.getLogger(__name__)


class DatasetLoader:
    """Host facade that resolves one Loader Plugin then decodes raw batches."""

    def __init__(
        self,
        *,
        memory_bytes: int = 128 * 1024 * 1024,
        format: str | None = None,
        split: str = "train",
        registry: PluginRegistry | None = None,
    ) -> None:
        if memory_bytes <= 0:
            raise ValueError("dataset loader memory budget must be positive")
        if not split.strip():
            raise ValueError("dataset split must not be empty")
        self.memory_bytes = memory_bytes
        self.format = format
        self.split = split
        self._registry = registry
        self.name = "loader-dispatch"
        self.version = "1"
        self.last_plan: DatasetLoadingPlan | None = None
        self.last_acquired: DatasetProvenance | None = None

    @property
    def registry(self) -> PluginRegistry:
        if self._registry is None:
            self._registry = plugin_registry()
        return self._registry

    def load(self, source: str | Path) -> Iterator[InputBatch]:
        source_text = str(source)
        _LOG.info(
            "loader_load_begin source_kind=%s format_hint=%s split=%s",
            "remote" if source_text.startswith(("hf:", "huggingface:", "modelscope:")) else "local",
            self.format,
            self.split,
        )
        confused = dataset_profile_used_as_locator(source_text)
        if confused is not None:
            raise _missing_local_source(source_text, Path(source_text).expanduser().resolve())
        path = Path(source_text).expanduser().resolve()
        context = LoaderContext(self.memory_bytes, self.split)
        remote_hint = source_text.startswith(("hf:", "huggingface:", "modelscope:")) or (
            "/" in source_text and not path.suffix
        )
        if not path.exists() and remote_hint:
            if self.format is not None:
                raise LoaderError("dataset.format applies only to local dataset sources")
            yield from self._load_remote(source_text, context)
            _LOG.info("loader_load_complete loader=%s version=%s", self.name, self.version)
            return
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            raise _missing_local_source(source_text, path)
        spec = self._resolve_local(path, format_hint=self.format)
        handler = self._create(spec, context)
        self.name = handler.name
        self.version = getattr(handler, "version", spec.version)
        yield from self._relay(handler, handler.load_local(path, format_hint=spec.name))

    def _load_remote(
        self, locator: str, context: LoaderContext
    ) -> Iterator[InputBatch]:
        provider, _repository, _revision = _parse_remote_locator(locator)
        candidates = self._resolve_remote_candidates(locator)
        errors: list[BaseException] = []
        for index, spec in enumerate(candidates):
            handler = self._create(spec, context)
            try:
                yield from self._relay(handler, handler.load_remote(locator))
            except LoaderError as error:
                errors.append(error)
                cause = error.__cause__ or error
                explicit = provider is not None
                last = index + 1 >= len(candidates)
                if explicit or last or not _allows_provider_advance(cause):
                    self.name = handler.name
                    self.version = getattr(handler, "version", spec.version)
                    raise
                continue
            self.name = handler.name
            self.version = getattr(handler, "version", spec.version)
            return
        if errors:
            raise errors[-1]
        raise LoaderError(f"no Loader Plugin could load {locator!r}")

    def _create(self, spec: PluginSpec, context: LoaderContext):
        return self.registry.create(
            "loader", spec.name, {}, context=context, instance_name=spec.name
        ).provider

    def _resolve_local(self, path: Path, *, format_hint: str | None) -> PluginSpec:
        specs = self.registry.all("loader")
        if format_hint is not None:
            try:
                spec = self.registry.resolve("loader", format_hint)
            except ValueError as error:
                available = ", ".join(item.name for item in specs) or "<none>"
                raise LoaderError(
                    f"unknown dataset format {format_hint!r}; available: {available}"
                ) from error
            self._validate_local_claim(path, spec)
            return spec
        if path.is_file():
            suffix = path.suffix.lower()
            matches = tuple(spec for spec in specs if suffix in _suffixes(spec))
            if not matches:
                raise LoaderError(f"cannot infer a supported dataset format from {path}")
            if len(matches) > 1:
                names = ", ".join(item.name for item in matches)
                raise LoaderError(f"ambiguous Loader Plugins for suffix {suffix!r}: {names}")
            return matches[0]
        claimed = {suffix: spec for spec in specs for suffix in _suffixes(spec)}
        suffixes = {
            file.suffix.lower()
            for file in iter_disk_sorted_files(path, recursive=True, suffixes=set(claimed))
            if not any(part.startswith(".") for part in file.relative_to(path).parts)
        }
        if not suffixes:
            raise LoaderError(f"dataset source contains no supported files: {path}")
        if len(suffixes) > 1:
            formats = ", ".join(sorted(item.removeprefix(".") for item in suffixes))
            raise LoaderError(
                f"dataset source contains multiple formats ({formats}); use a single-format directory"
            )
        return claimed[next(iter(suffixes))]

    def _validate_local_claim(self, path: Path, spec: PluginSpec) -> None:
        suffixes = _suffixes(spec)
        if path.is_file() and path.suffix.lower() not in suffixes:
            raise LoaderError(
                f"configured dataset format {spec.name!r} does not match {path.name!r}"
            )
        if path.is_dir() and not any(
            not any(part.startswith(".") for part in file.relative_to(path).parts)
            for file in iter_disk_sorted_files(path, recursive=True, suffixes=set(suffixes))
        ):
            raise LoaderError(f"dataset source contains no {spec.name} files: {path}")

    def _resolve_remote_candidates(self, locator: str) -> tuple[PluginSpec, ...]:
        provider, _repository, _revision = _parse_remote_locator(locator)
        specs = self.registry.all("loader")
        if provider is not None:
            matches = tuple(spec for spec in specs if provider in _schemes(spec))
            if not matches:
                raise LoaderError(
                    f"no Loader Plugin claims Hub scheme {provider!r} for {locator!r}"
                )
            if len(matches) > 1:
                names = ", ".join(item.name for item in matches)
                raise LoaderError(
                    f"ambiguous Loader Plugins for scheme {provider!r}: {names}"
                )
            return matches
        preferred = tuple(spec for spec in specs if spec.capabilities["unprefixed_hub"])
        remaining = tuple(
            spec for spec in specs if _schemes(spec) and spec not in preferred
        )
        candidates = preferred + remaining
        if not candidates:
            raise LoaderError(f"no Hub Loader Plugin available for {locator!r}")
        return candidates

    def _relay(self, handler, batches: Iterator[InputBatch]) -> Iterator[InputBatch]:
        self.name = handler.name
        self.version = getattr(handler, "version", self.version)
        for batch in batches:
            self.last_plan = getattr(handler, "last_plan", None)
            self.last_acquired = getattr(handler, "last_acquired", None)
            yield batch
        self.last_plan = getattr(handler, "last_plan", None)
        self.last_acquired = getattr(handler, "last_acquired", None)
        _LOG.debug("loader_batches_relayed loader=%s version=%s", self.name, self.version)


def _missing_local_source(source_text: str, path: Path) -> LoaderError:
    plugin = dataset_profile_used_as_locator(source_text) or dataset_profile_used_as_locator(
        path
    )
    if plugin is None:
        return LoaderError(f"dataset source does not exist: {path}")
    return LoaderError(
        f"dataset source does not exist: {path}. "
        f"{source_text.strip()!r} is Dataset Profile identity (plugin {plugin}), not a file. "
        "Use a JSONL/dir/Hub locator such as data/openqa.jsonl or openai/gsm8k."
    )


def _suffixes(spec: PluginSpec) -> tuple[str, ...]:
    return tuple(str(value) for value in spec.capabilities["suffixes"])


def _schemes(spec: PluginSpec) -> tuple[str, ...]:
    return tuple(str(value) for value in spec.capabilities["schemes"])

__all__ = [
    "DatasetLoader",
    "DatasetLoadingPlan",
    "DatasetProvenance",
    "LoaderError",
]
