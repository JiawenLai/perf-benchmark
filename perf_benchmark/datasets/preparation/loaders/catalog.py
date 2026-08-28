"""Discover Loader Plugins and resolve exactly one match per locator."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import logging
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders.contract import (
    LOADER_ENTRY_POINT_GROUP,
    LoaderDefinition,
)
from perf_benchmark.datasets.preparation.loaders.support import LoaderError
from perf_benchmark.datasets.path_index import iter_disk_sorted_files


_LOG = logging.getLogger(__name__)


class LoaderCatalog:
    def __init__(self, definitions: Iterable[LoaderDefinition]) -> None:
        values = tuple(definitions)
        names = [item.name for item in values]
        if len(names) != len(set(names)):
            raise ValueError("duplicate Loader Plugin definition")
        self._definitions = {item.name: item for item in values}

    @classmethod
    def discover(cls) -> "LoaderCatalog":
        from importlib.metadata import entry_points

        definitions: list[LoaderDefinition] = []
        discovered = entry_points()
        if hasattr(discovered, "select"):
            points = discovered.select(group=LOADER_ENTRY_POINT_GROUP)
        elif isinstance(discovered, Mapping):
            points = discovered.get(LOADER_ENTRY_POINT_GROUP, ())
        else:
            points = ()
        if not points:
            from perf_benchmark.plugins.loader import register_loaders

            register_loaders(_Collector(definitions))
        else:
            # Entry-point ordering is implementation-defined.  Sort by the
            # canonical name so the loader catalog and ambiguity diagnostics
            # are reproducible across environments.
            for point in sorted(points, key=lambda item: item.name):
                loaded = point.load()
                if not callable(loaded):
                    raise TypeError(
                        f"loader entry point {point.name!r} must be a register callable"
                    )
                loaded(_Collector(definitions))
        _LOG.info(
            "loader_catalog_discovery_complete definitions=%d names=%s",
            len(definitions),
            tuple(sorted(item.name for item in definitions)),
        )
        return cls(definitions)

    def all(self) -> tuple[LoaderDefinition, ...]:
        return tuple(self._definitions.values())

    def resolve_local(
        self, path: Path, *, format_hint: str | None = None
    ) -> LoaderDefinition:
        if format_hint is not None:
            try:
                definition = self._definitions[format_hint]
            except KeyError as error:
                available = ", ".join(sorted(self._definitions)) or "<none>"
                raise LoaderError(
                    f"unknown dataset format {format_hint!r}; available: {available}"
                ) from error
            if path.is_file():
                suffix = path.suffix.lower()
                if suffix not in definition.suffixes:
                    raise LoaderError(
                        f"configured dataset format {format_hint!r} does not match {path.name!r}"
                    )
            else:
                count = sum(1 for _ in self._files_for(path, definition))
                if count == 0:
                    raise LoaderError(
                        f"dataset source contains no {format_hint} files: {path}"
                    )
            return definition

        if path.is_file():
            suffix = path.suffix.lower()
            matches = [
                item for item in self._definitions.values() if suffix in item.suffixes
            ]
            if not matches:
                raise LoaderError(f"cannot infer a supported dataset format from {path}")
            if len(matches) > 1:
                names = ", ".join(sorted(item.name for item in matches))
                raise LoaderError(
                    f"ambiguous Loader Plugins for suffix {suffix!r}: {names}"
                )
            return matches[0]

        suffix_counts: dict[str, int] = {}
        claimed = {
            suffix: item
            for item in self._definitions.values()
            for suffix in item.suffixes
        }
        for file in iter_disk_sorted_files(
            path, recursive=True, suffixes=set(claimed)
        ):
            if any(part.startswith(".") for part in file.relative_to(path).parts):
                continue
            suffix = file.suffix.lower()
            suffix_counts[suffix] = suffix_counts.get(suffix, 0) + 1
        if not suffix_counts:
            raise LoaderError(f"dataset source contains no supported files: {path}")
        if len(suffix_counts) > 1:
            formats = ", ".join(
                sorted(item.removeprefix(".") for item in suffix_counts)
            )
            raise LoaderError(
                f"dataset source contains multiple formats ({formats}); "
                "use a single-format directory"
            )
        suffix = next(iter(suffix_counts))
        return claimed[suffix]

    def resolve_remote_candidates(self, locator: str) -> tuple[LoaderDefinition, ...]:
        from perf_benchmark.datasets.preparation.loaders.support import (
            _parse_remote_locator,
        )

        provider, _repository, _revision = _parse_remote_locator(locator)
        if provider is not None:
            matches = [
                item
                for item in self._definitions.values()
                if provider in item.schemes
            ]
            if not matches:
                raise LoaderError(
                    f"no Loader Plugin claims Hub scheme {provider!r} for {locator!r}"
                )
            if len(matches) > 1:
                names = ", ".join(sorted(item.name for item in matches))
                raise LoaderError(
                    f"ambiguous Loader Plugins for scheme {provider!r}: {names}"
                )
            return (matches[0],)

        ordered = [
            item for item in self._definitions.values() if item.unprefixed_hub
        ]
        ordered.extend(
            item
            for item in self._definitions.values()
            if item.schemes and not item.unprefixed_hub and item not in ordered
        )
        if not ordered:
            raise LoaderError(f"no Hub Loader Plugin available for {locator!r}")
        return tuple(ordered)

    @staticmethod
    def _files_for(path: Path, definition: LoaderDefinition):
        for file in iter_disk_sorted_files(
            path, recursive=True, suffixes=set(definition.suffixes)
        ):
            if any(part.startswith(".") for part in file.relative_to(path).parts):
                continue
            yield file


class _Collector:
    def __init__(self, sink: list[LoaderDefinition]) -> None:
        self._sink = sink

    def register(self, definition: LoaderDefinition) -> None:
        self._sink.append(definition)


__all__ = ["LoaderCatalog"]
