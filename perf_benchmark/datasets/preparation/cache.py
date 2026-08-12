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
    """Private verified cache for immutable Prepared Dataset artifacts."""

    def __init__(
        self,
        root: str | os.PathLike[str],
    ) -> None:
        self.root = Path(root).resolve()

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
        try:
            if not (location / PreparedDatasetStore.METADATA_NAME).is_file():
                raise ValueError("prepared dataset metadata is missing")
            reference = PreparedDatasetStore.reference(location)
        except (OSError, ValueError):
            self._remove_entry(location)
            return CacheLookup("miss", key=key)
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
        return key

    def cleanup(self) -> int:
        if not self.root.exists():
            return 0
        count = 0
        for child in tuple(self.root.iterdir()):
            self._remove_entry(child)
            count += 1
        return count

    @staticmethod
    def _remove_entry(location: Path) -> None:
        if location.is_symlink() or location.is_file():
            location.unlink(missing_ok=True)
        elif location.is_dir():
            shutil.rmtree(location, ignore_errors=True)

    @staticmethod
    def key(
        normalized_startup_config: Mapping[str, Any],
        resource_locator: str,
        seed: int,
        profile_binding,
    ) -> str:
        preparation_config = dict(normalized_startup_config)
        if preparation_config.get("generation") is None:
            preparation_config.pop("unit_kind", None)
        payload = {
            "config": _jsonable(preparation_config),
            "preparation_contract_version": PreparedDatasetStore.SCHEMA_VERSION,
            "profile": _profile_identity(profile_binding),
            "resource_locator": resource_locator,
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


__all__ = ["CacheLookup", "PreparedDatasetCache"]
