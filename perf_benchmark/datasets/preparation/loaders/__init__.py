"""Dataset Loading facade: discover Loader Plugins and auto-dispatch by locator."""

from __future__ import annotations

from collections.abc import Iterator
import logging
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders.catalog import LoaderCatalog
from perf_benchmark.datasets.preparation.loaders.contract import LoaderContext
from perf_benchmark.datasets.preparation.loaders.support import (
    DatasetLoadingPlan,
    DatasetProvenance,
    LoaderError,
    _allows_provider_advance,
    _parse_remote_locator,
)
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch
from perf_benchmark.plugins.host.dataset_aliases import dataset_profile_used_as_locator


_LOG = logging.getLogger(__name__)


class DatasetLoader:
    """Host facade that resolves one Loader Plugin then decodes raw batches."""

    def __init__(
        self,
        *,
        memory_bytes: int = 128 * 1024 * 1024,
        format: str | None = None,
        split: str = "train",
        catalog: LoaderCatalog | None = None,
    ) -> None:
        if memory_bytes <= 0:
            raise ValueError("dataset loader memory budget must be positive")
        if not split.strip():
            raise ValueError("dataset split must not be empty")
        self.memory_bytes = memory_bytes
        self.format = format
        self.split = split
        self._catalog = catalog
        self.name = "loader-dispatch"
        self.version = "1"
        self.last_plan: DatasetLoadingPlan | None = None
        self.last_acquired: DatasetProvenance | None = None

    @property
    def catalog(self) -> LoaderCatalog:
        if self._catalog is None:
            self._catalog = LoaderCatalog.discover()
        return self._catalog

    def load(self, source: str | Path) -> Iterator[ProfileInputBatch]:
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
        definition = self.catalog.resolve_local(path, format_hint=self.format)
        handler = definition.factory(context)
        self.name = handler.name
        self.version = getattr(handler, "version", definition.version)
        yield from self._relay(handler, handler.load_local(path, format_hint=definition.name))

    def _load_remote(
        self, locator: str, context: LoaderContext
    ) -> Iterator[ProfileInputBatch]:
        provider, _repository, _revision = _parse_remote_locator(locator)
        candidates = self.catalog.resolve_remote_candidates(locator)
        errors: list[BaseException] = []
        for index, definition in enumerate(candidates):
            handler = definition.factory(context)
            try:
                yield from self._relay(handler, handler.load_remote(locator))
            except LoaderError as error:
                errors.append(error)
                cause = error.__cause__ or error
                explicit = provider is not None
                last = index + 1 >= len(candidates)
                if explicit or last or not _allows_provider_advance(cause):
                    self.name = handler.name
                    self.version = getattr(handler, "version", definition.version)
                    raise
                continue
            self.name = handler.name
            self.version = getattr(handler, "version", definition.version)
            return
        if errors:
            raise errors[-1]
        raise LoaderError(f"no Loader Plugin could load {locator!r}")

    def _relay(self, handler, batches: Iterator[ProfileInputBatch]) -> Iterator[ProfileInputBatch]:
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

__all__ = [
    "DatasetLoader",
    "DatasetLoadingPlan",
    "DatasetProvenance",
    "LoaderCatalog",
    "LoaderError",
]
