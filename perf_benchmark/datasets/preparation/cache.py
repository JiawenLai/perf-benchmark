from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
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
    """Best-effort preparation cache; a hit is an optimization, not provenance."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root).resolve()

    def lookup(
        self,
        normalized_startup_config: Mapping[str, Any],
        resource_locator: str,
        seed: int,
        *,
        bypass: bool = False,
    ) -> CacheLookup:
        key = self.key(normalized_startup_config, resource_locator, seed)
        if bypass:
            return CacheLookup("bypass", key=key)
        location = self.root / key
        if (location / PreparedDatasetStore.DATABASE_NAME).is_file():
            try:
                reference = PreparedDatasetStore.reference(location)
            except ValueError:
                return CacheLookup("miss", key=key)
            return CacheLookup("hit", reference, key=key)
        if (location / "records.jsonl").is_file() and (
            location / "preparation-journal.json"
        ).is_file():
            reference = PreparedDatasetRef(location, "canonical-workload-v1", "jsonl")
            return CacheLookup("hit", reference, key=key)
        return CacheLookup("miss", key=key)

    def store(
        self,
        normalized_startup_config: Mapping[str, Any],
        resource_locator: str,
        seed: int,
        reference: PreparedDatasetRef,
    ) -> str:
        key = self.key(normalized_startup_config, resource_locator, seed)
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
        return key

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
        normalized_startup_config: Mapping[str, Any], resource_locator: str, seed: int
    ) -> str:
        payload = {
            "config": _jsonable(normalized_startup_config),
            "resource_locator": resource_locator,
            "seed": seed,
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json"))
    if hasattr(value, "value") and not isinstance(value, (str, bytes)):
        return value.value
    return value


__all__ = ["CacheLookup", "PreparedDatasetCache"]
