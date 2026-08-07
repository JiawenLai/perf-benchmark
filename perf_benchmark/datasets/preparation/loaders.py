from __future__ import annotations

import json
import importlib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Callable

from perf_benchmark.core.resource_locator import (
    ResourceLocationKind,
    ResourceLocatorError,
    locate_resource,
)


LOADER_ENTRY_POINT_GROUP = "perf_benchmark.dataset_loaders"


class LoaderErrorKind(str, Enum):
    UNAVAILABLE = "unavailable"
    NOT_FOUND = "not-found"
    TERMINAL = "terminal"


class LoaderError(RuntimeError):
    def __init__(self, message: str, *, kind: LoaderErrorKind = LoaderErrorKind.TERMINAL) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class LoaderCapabilities:
    formats: tuple[str, ...]
    bounded_batches: bool = True
    preserves_physical_values: bool = True
    emits_canonical_records: bool = False


@dataclass(frozen=True, slots=True)
class PhysicalRecord:
    source_ref: str
    source_order: int
    value: object


@dataclass(frozen=True, slots=True)
class PhysicalBatch:
    records: tuple[PhysicalRecord, ...]


@dataclass(frozen=True, slots=True)
class AcquiredDataset:
    provider: str
    resolved_revision: str | None
    batches: Iterable[PhysicalBatch]
    integrity: Mapping[str, object] | None = None


class LoaderResolutionChain:
    """Fixed acquisition chain owned by the Loader implementation."""

    def __init__(self, stages: Iterable[object]) -> None:
        self.stages = tuple(stages)
        if not self.stages:
            raise ValueError("Loader resolution chain must not be empty")
        self.last_acquired: AcquiredDataset | None = None

    @classmethod
    def default(
        cls, *, batch_rows: int = 1024, batch_bytes: int = 8 * 1024 * 1024
    ) -> "LoaderResolutionChain":
        return cls(
            (
                _LocalProvider(batch_rows=batch_rows, batch_bytes=batch_bytes),
                _HuggingFaceProvider(batch_rows=batch_rows, batch_bytes=batch_bytes),
                _ModelScopeProvider(batch_rows=batch_rows, batch_bytes=batch_bytes),
            )
        )

    def acquire(self, locator: str | Path) -> AcquiredDataset:
        failures: list[str] = []
        for stage in self.stages:
            try:
                acquired = stage.acquire(str(locator))
            except LoaderError as error:
                if error.kind not in {LoaderErrorKind.UNAVAILABLE, LoaderErrorKind.NOT_FOUND}:
                    raise
                failures.append(f"{stage.name}: {error.kind.value}")
                continue
            self.last_acquired = acquired
            return acquired
        raise LoaderError(
            f"dataset resource was not found by the fixed provider chain ({'; '.join(failures)})",
            kind=LoaderErrorKind.TERMINAL,
        )

    def load(self, locator: str | Path) -> Iterator[PhysicalBatch]:
        yield from self.acquire(locator).batches


class _LocalProvider:
    name = "local"

    def __init__(self, *, batch_rows: int, batch_bytes: int) -> None:
        self.loader = LocalJsonLoader(batch_rows=batch_rows, batch_bytes=batch_bytes)

    def acquire(self, locator: str) -> AcquiredDataset:
        try:
            located = locate_resource(locator, resource_kind="dataset")
        except ResourceLocatorError as error:
            raise LoaderError(str(error), kind=LoaderErrorKind.TERMINAL) from error
        if located.kind is ResourceLocationKind.HUB:
            raise LoaderError("resource is not local", kind=LoaderErrorKind.NOT_FOUND)
        assert located.path is not None
        return AcquiredDataset("local", None, self.loader.load(located.path))


class _HuggingFaceProvider:
    name = "huggingface"

    def __init__(self, *, batch_rows: int, batch_bytes: int) -> None:
        self.batch_rows = batch_rows
        self.batch_bytes = batch_bytes

    def acquire(self, locator: str) -> AcquiredDataset:
        try:
            datasets = importlib.import_module("datasets")
            hub = importlib.import_module("huggingface_hub")
        except (ImportError, ModuleNotFoundError) as error:
            raise LoaderError(
                "HuggingFace dataset SDK is unavailable", kind=LoaderErrorKind.UNAVAILABLE
            ) from error
        try:
            metadata = hub.HfApi().dataset_info(repo_id=locator, revision=None)
            revision = str(getattr(metadata, "sha", "") or "")
            if not revision:
                raise LoaderError("HuggingFace did not provide a resolved revision")
            subsets = tuple(datasets.get_dataset_config_names(locator, revision=revision))
            if len(subsets) != 1:
                raise LoaderError(
                    f"HuggingFace dataset requires one explicit subset; available: {', '.join(subsets)}"
                )
            splits = tuple(
                datasets.get_dataset_split_names(locator, subsets[0], revision=revision)
            )
            if len(splits) != 1:
                raise LoaderError(
                    f"HuggingFace dataset requires one explicit split; available: {', '.join(splits)}"
                )
            rows = datasets.load_dataset(
                locator,
                subsets[0],
                split=splits[0],
                revision=revision,
                streaming=True,
            )
        except LoaderError:
            raise
        except Exception as error:
            raise LoaderError(
                f"HuggingFace acquisition failed for {locator}: {type(error).__name__}",
                kind=_provider_error_kind(error),
            ) from error
        return AcquiredDataset(
            "huggingface",
            revision,
            _rows_to_batches(
                rows,
                source_prefix=f"huggingface://{locator}@{revision}",
                batch_rows=self.batch_rows,
                batch_bytes=self.batch_bytes,
            ),
            integrity={"resolved_revision": revision},
        )


class _ModelScopeProvider:
    name = "modelscope"

    def __init__(self, *, batch_rows: int, batch_bytes: int) -> None:
        self.batch_rows = batch_rows
        self.batch_bytes = batch_bytes

    def acquire(self, locator: str) -> AcquiredDataset:
        try:
            importlib.import_module("modelscope")
            api_module = importlib.import_module("modelscope.hub.api")
            dataset_module = importlib.import_module("modelscope.msdatasets")
        except (ImportError, ModuleNotFoundError) as error:
            raise LoaderError(
                "ModelScope dataset SDK is unavailable", kind=LoaderErrorKind.UNAVAILABLE
            ) from error
        try:
            metadata = api_module.HubApi().get_dataset_info(locator, revision=None)
            revision = _metadata_revision(metadata)
            if not revision:
                raise LoaderError("ModelScope did not provide a resolved revision")
            rows = dataset_module.MsDataset.load(
                locator, version=revision, use_streaming=True
            )
        except LoaderError:
            raise
        except Exception as error:
            raise LoaderError(
                f"ModelScope acquisition failed for {locator}: {type(error).__name__}",
                kind=_provider_error_kind(error),
            ) from error
        return AcquiredDataset(
            "modelscope",
            revision,
            _rows_to_batches(
                rows,
                source_prefix=f"modelscope://{locator}@{revision}",
                batch_rows=self.batch_rows,
                batch_bytes=self.batch_bytes,
            ),
            integrity={"resolved_revision": revision},
        )


class LocalJsonLoader:
    def __init__(self, *, batch_rows: int = 1024, batch_bytes: int = 8 * 1024 * 1024) -> None:
        if batch_rows <= 0 or batch_bytes <= 0:
            raise ValueError("loader batch bounds must be positive")
        self.batch_rows = batch_rows
        self.batch_bytes = batch_bytes

    def load(self, source: str | Path) -> Iterator[PhysicalBatch]:
        path = Path(source).expanduser().resolve()
        if not path.exists():
            raise LoaderError(f"local dataset source does not exist: {path}")
        if path.is_dir():
            yield from self._load_directory(path)
            return
        suffix = path.suffix.lower()
        if suffix not in {".json", ".jsonl"}:
            raise LoaderError(f"local-json loader does not support {path.suffix!r}")
        try:
            if suffix == ".jsonl":
                yield from self._load_jsonl(path)
            else:
                yield from self._load_json(path)
        except LoaderError:
            raise
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise LoaderError(f"failed to read local dataset {path}: {error}") from error

    def _load_directory(self, path: Path) -> Iterator[PhysicalBatch]:
        files = tuple(sorted(
            item for item in path.rglob("*")
            if item.is_file() and item.suffix.lower() in {".json", ".jsonl"}
            and not any(part.startswith(".") for part in item.relative_to(path).parts)
        ))
        if not files:
            raise LoaderError(f"local-json source directory contains no JSON files: {path}")
        suffixes = {item.suffix.lower() for item in files}
        if len(suffixes) != 1:
            raise LoaderError("local-json source directory contains mixed JSON and JSONL files")
        source_order = 0
        buffered: list[PhysicalRecord] = []
        buffered_bytes = 0
        for file in files:
            records = self._records(file)
            for record in records:
                encoded = len(json.dumps(record.value, ensure_ascii=False).encode("utf-8"))
                if buffered and (len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes):
                    yield PhysicalBatch(tuple(buffered))
                    buffered, buffered_bytes = [], 0
                buffered.append(PhysicalRecord(record.source_ref, source_order, record.value))
                source_order += 1
                buffered_bytes += encoded
        if buffered:
            yield PhysicalBatch(tuple(buffered))

    def _load_jsonl(self, path: Path) -> Iterator[PhysicalBatch]:
        yield from self._batch(self._records(path))

    def _load_json(self, path: Path) -> Iterator[PhysicalBatch]:
        yield from self._batch(self._json_records(path))

    def _json_records(self, path: Path) -> Iterator[PhysicalRecord]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise LoaderError(f"failed to decode {path}: {error}") from error
        if isinstance(value, list):
            yield from (
                PhysicalRecord(f"{path}:$[{index}]", index, item)
                for index, item in enumerate(value)
            )
        elif isinstance(value, Mapping):
            yield PhysicalRecord(f"{path}:$", 0, value)
        else:
            raise LoaderError(f"JSON source must contain an object or array: {path}")

    def _records(self, path: Path) -> Iterator[PhysicalRecord]:
        if path.suffix.lower() == ".json":
            yield from self._json_records(path)
            return
        try:
            with path.open("r", encoding="utf-8") as stream:
                for line_number, line in enumerate(stream, start=1):
                    if not line.strip():
                        continue
                    try:
                        value = json.loads(line)
                    except json.JSONDecodeError as error:
                        raise LoaderError(
                            f"failed to decode {path} line {line_number}: {error.msg}"
                        ) from error
                    yield PhysicalRecord(f"{path}:{line_number}", line_number - 1, value)
        except LoaderError:
            raise
        except (OSError, UnicodeError) as error:
            raise LoaderError(f"failed to read {path}: {error}") from error

    def _batch(self, records: Iterable[PhysicalRecord]) -> Iterator[PhysicalBatch]:
        buffered: list[PhysicalRecord] = []
        buffered_bytes = 0
        for record in records:
            encoded = len(json.dumps(record.value, ensure_ascii=False).encode("utf-8"))
            if buffered and (len(buffered) >= self.batch_rows or buffered_bytes + encoded > self.batch_bytes):
                yield PhysicalBatch(tuple(buffered))
                buffered, buffered_bytes = [], 0
            buffered.append(record)
            buffered_bytes += encoded
        if buffered:
            yield PhysicalBatch(tuple(buffered))


@dataclass(frozen=True, slots=True)
class LoaderDefinition:
    name: str
    version: str
    capabilities: LoaderCapabilities
    create: Callable[[Mapping[str, Any]], Any]
    origin: str = "builtin"

    def __post_init__(self) -> None:
        if not self.name or not self.version:
            raise ValueError("loader identity must not be empty")


class LoaderCatalog:
    def __init__(self, definitions: Iterable[LoaderDefinition]) -> None:
        values = tuple(definitions)
        names = [item.name for item in values]
        if len(names) != len(set(names)):
            raise ValueError("duplicate dataset loader definition")
        self._definitions = {item.name: item for item in values}

    @classmethod
    def discover(cls) -> "LoaderCatalog":
        definitions = list(built_in_loader_definitions())
        discovered = entry_points()
        if hasattr(discovered, "select"):
            points = discovered.select(group=LOADER_ENTRY_POINT_GROUP)
        elif isinstance(discovered, Mapping):
            points = discovered.get(LOADER_ENTRY_POINT_GROUP, ())
        else:
            points = ()
        for point in points:
            loaded = point.load()
            definition = loaded() if callable(loaded) and not isinstance(loaded, LoaderDefinition) else loaded
            if not isinstance(definition, LoaderDefinition):
                raise TypeError(f"loader entry point {point.name!r} did not return LoaderDefinition")
            definitions.append(
                LoaderDefinition(
                    definition.name, definition.version, definition.capabilities, definition.create,
                    origin=f"entry-point:{point.name}",
                )
            )
        return cls(definitions)

    def resolve(self, name: str) -> LoaderDefinition:
        try:
            return self._definitions[name]
        except KeyError as error:
            available = ", ".join(sorted(self._definitions)) or "<none>"
            raise ValueError(f"unknown dataset loader {name!r}; available: {available}") from error

    def definitions(self) -> tuple[LoaderDefinition, ...]:
        return tuple(self._definitions.values())


def built_in_loader_definitions() -> tuple[LoaderDefinition, ...]:
    return (
        LoaderDefinition(
            name="local-json",
            version="1",
            capabilities=LoaderCapabilities(("json", "jsonl")),
            create=lambda settings: LoaderResolutionChain.default(
                batch_rows=int(settings.get("batch_rows", 1024)),
                batch_bytes=int(settings.get("batch_bytes", 8 * 1024 * 1024)),
            ),
        ),
    )


def _rows_to_batches(
    rows: Iterable[object],
    *,
    source_prefix: str,
    batch_rows: int,
    batch_bytes: int,
) -> Iterator[PhysicalBatch]:
    buffered: list[PhysicalRecord] = []
    buffered_bytes = 0
    for source_order, row in enumerate(rows):
        if hasattr(row, "as_py"):
            row = row.as_py()
        if not isinstance(row, Mapping):
            try:
                row = dict(row)
            except (TypeError, ValueError) as error:
                raise LoaderError(
                    f"provider row {source_order} is not an object"
                ) from error
        encoded = len(json.dumps(row, ensure_ascii=False, default=str).encode("utf-8"))
        if buffered and (len(buffered) >= batch_rows or buffered_bytes + encoded > batch_bytes):
            yield PhysicalBatch(tuple(buffered))
            buffered, buffered_bytes = [], 0
        buffered.append(PhysicalRecord(f"{source_prefix}#row-{source_order + 1}", source_order, row))
        buffered_bytes += encoded
    if buffered:
        yield PhysicalBatch(tuple(buffered))


def _provider_error_kind(error: BaseException) -> LoaderErrorKind:
    name = type(error).__name__.lower()
    message = str(error).lower()
    if "notfound" in name or "not found" in message or "404" in message:
        return LoaderErrorKind.NOT_FOUND
    return LoaderErrorKind.TERMINAL


def _metadata_revision(metadata: object) -> str | None:
    keys = ("commit_id", "commitId", "CommitId", "sha", "Sha", "SHA")
    if isinstance(metadata, Mapping):
        value = next((metadata.get(key) for key in keys if metadata.get(key)), None)
    else:
        value = next(
            (getattr(metadata, key) for key in keys if getattr(metadata, key, None)),
            None,
        )
    return None if value is None else str(value)


__all__ = [
    "LOADER_ENTRY_POINT_GROUP", "AcquiredDataset", "LoaderCatalog", "LoaderDefinition",
    "LoaderError", "LoaderErrorKind", "LoaderCapabilities", "LoaderResolutionChain",
    "LocalJsonLoader", "PhysicalBatch", "PhysicalRecord", "built_in_loader_definitions",
]
