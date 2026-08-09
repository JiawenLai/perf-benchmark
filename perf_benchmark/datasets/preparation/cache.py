from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from perf_benchmark.datasets.preparation import PreparedDatasetRef, PreparedDatasetStore


@dataclass(frozen=True, slots=True)
class CacheLookup:
    status: str
    reference: PreparedDatasetRef | None = None
    key: str = ""


class PreparedDatasetCache:
    """Private verified cache for immutable Prepared Dataset artifacts."""

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        max_entries: int = 8,
        ttl_seconds: int = 24 * 60 * 60,
    ) -> None:
        self.root = Path(root).resolve()
        if max_entries <= 0 or ttl_seconds <= 0:
            raise ValueError("Prepared Dataset cache bounds must be positive")
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds

    def lookup(
        self,
        normalized_startup_config: Mapping[str, Any],
        resource_locator: str,
        seed: int,
        profile_binding,
        *,
        bypass: bool = False,
    ) -> CacheLookup:
        key = self.key(
            normalized_startup_config, resource_locator, seed, profile_binding
        )
        if bypass:
            return CacheLookup("bypass", key=key)
        location = self.root / key
        if not (location / PreparedDatasetStore.METADATA_NAME).is_file():
            return CacheLookup("miss", key=key)
        try:
            reference = PreparedDatasetStore.reference(location)
        except ValueError:
            return CacheLookup("miss", key=key)
        os.utime(location)
        return CacheLookup("hit", reference, key=key)

    def store(
        self,
        normalized_startup_config: Mapping[str, Any],
        resource_locator: str,
        seed: int,
        profile_binding,
        reference: PreparedDatasetRef,
    ) -> str:
        key = self.key(
            normalized_startup_config, resource_locator, seed, profile_binding
        )
        self.root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{key}.", dir=self.root))
        try:
            shutil.copytree(reference.location, staging / "prepared")
            target = self.root / key
            if target.exists():
                shutil.rmtree(target)
            (staging / "prepared").rename(target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self._prune()
        return key

    def _prune(self) -> None:
        now = time.time()
        entries = sorted(
            (item for item in self.root.iterdir() if item.is_dir()),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for index, entry in enumerate(entries):
            expired = now - entry.stat().st_mtime > self.ttl_seconds
            if expired or index >= self.max_entries:
                shutil.rmtree(entry)

    def cleanup(self) -> int:
        if not self.root.exists():
            return 0
        count = 0
        for child in tuple(self.root.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
                count += 1
        return count

    @staticmethod
    def key(
        normalized_startup_config: Mapping[str, Any],
        resource_locator: str,
        seed: int,
        profile_binding,
    ) -> str:
        payload = {
            "config": _jsonable(normalized_startup_config),
            "profile": _profile_identity(profile_binding),
            "resource_locator": resource_locator,
            "resource_fingerprint": _resource_fingerprint(resource_locator),
            "seed": seed,
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


def _profile_identity(profile_binding) -> dict[str, Any] | None:
    if profile_binding is None:
        return None
    definition = profile_binding.definition
    return {
        "name": definition.name,
        "version": definition.version,
        "slot_contract_version": profile_binding.contract_version,
        "settings": _jsonable(profile_binding.settings),
    }


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        items = [
            [_jsonable(key), _jsonable(item)] for key, item in value.items()
        ]
        return {
            "_mapping": sorted(
                items,
                key=lambda item: json.dumps(
                    item[0], ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ),
            )
        }
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json"))
    if hasattr(value, "value") and not isinstance(value, (str, bytes)):
        return value.value
    return value


def _resource_fingerprint(resource_locator: str) -> str:
    path = Path(resource_locator)
    if not path.exists():
        return "unresolved"
    digest = hashlib.sha256()
    files = (path,) if path.is_file() else tuple(
        item for item in sorted(path.rglob("*")) if item.is_file()
    )
    for item in files:
        digest.update(str(item.relative_to(path.parent if path.is_file() else path)).encode())
        digest.update(b"\0")
        with item.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


__all__ = ["CacheLookup", "PreparedDatasetCache"]
