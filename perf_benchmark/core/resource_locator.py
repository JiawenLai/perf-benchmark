from __future__ import annotations

import os
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from perf_benchmark.core.errors import ConfigurationError


HUB_PROVIDER_CHAIN = ("huggingface", "modelscope")
_HUB_ID = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$"
)
_FILE_SUFFIXES = {
    ".arrow",
    ".csv",
    ".ipc",
    ".json",
    ".jsonl",
    ".parquet",
    ".txt",
    ".xls",
    ".xlsx",
}


class ResourceLocatorError(ConfigurationError, ValueError):
    default_code = "resource_locator_error"
    default_stage = "resource_locator"


class ResourceLocationKind(str, Enum):
    LOCAL = "local"
    HUB = "hub"


@dataclass(frozen=True, slots=True)
class LocatedResource:
    kind: ResourceLocationKind
    requested: str
    path: Path | None = None
    resource_id: str | None = None

    @property
    def provider_chain(self) -> tuple[str, ...]:
        return HUB_PROVIDER_CHAIN if self.kind is ResourceLocationKind.HUB else ()

    @property
    def local_fallback_guidance(self) -> str:
        return local_fallback_guidance("resource")


def locate_resource(
    locator: str | os.PathLike[str],
    *,
    base_dir: str | os.PathLike[str] | None = None,
    resource_kind: str = "resource",
    require_local_exists: bool = True,
) -> LocatedResource:
    requested = os.fspath(locator).strip()
    if not requested:
        raise ResourceLocatorError(
            f"{resource_kind} locator must not be empty",
            fallback="specify-existing-local-path",
        )
    base = Path.cwd() if base_dir is None else Path(base_dir)
    expanded = Path(requested).expanduser()
    candidate = expanded if expanded.is_absolute() else base / expanded
    candidate = candidate.resolve()
    if candidate.exists():
        return LocatedResource(ResourceLocationKind.LOCAL, requested, path=candidate)
    if _is_explicit_local(requested):
        if not require_local_exists:
            return LocatedResource(ResourceLocationKind.LOCAL, requested, path=candidate)
        raise ResourceLocatorError(
            f"{resource_kind} explicit local path does not exist; "
            f"{local_fallback_guidance(resource_kind)}",
            fallback="specify-existing-local-path",
        )
    if _HUB_ID.fullmatch(requested):
        return LocatedResource(ResourceLocationKind.HUB, requested, resource_id=requested)
    raise ResourceLocatorError(
        f"{resource_kind} locator is neither an existing local path nor a namespace/name Hub ID; "
        f"{local_fallback_guidance(resource_kind)}",
        fallback="specify-existing-local-path",
    )


def local_fallback_guidance(resource_kind: str) -> str:
    return (
        f"download the {resource_kind} and configure an explicit local "
        f"{resource_kind} path"
    )


def _is_explicit_local(locator: str) -> bool:
    normalized = locator.replace("\\", "/")
    path = Path(locator).expanduser()
    if path.is_absolute() or normalized.startswith(("./", "../", "~/")):
        return True
    if normalized.endswith("/") or path.suffix.lower() in _FILE_SUFFIXES:
        return True
    return len(tuple(part for part in normalized.split("/") if part)) != 2
