from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.core.resource_identity import (
    ResolvedHubRevision,
    hub_license,
    modelscope_revision_evidence,
    redacted_identity,
    revision_evidence,
)


@dataclass(frozen=True, slots=True)
class CachedHubDataset:
    data_path: Path
    manifest_path: Path
    hub: str
    resolved_revision: str
    sha256: str


def materialize(source: Mapping[str, object]) -> CachedHubDataset:
    cache_root = _cache_root(source)
    cache_root.mkdir(parents=True, exist_ok=True)
    dataset, revision = str(source["dataset"]), str(source["revision"])
    failures: list[str] = []
    hub_priority = tuple(source.get("hub_priority") or ("modelscope", "huggingface"))
    for hub in hub_priority:
        try:
            evidence = _REVISION_RESOLVERS[str(hub)](dataset, revision)
            if evidence.requested_revision != revision:
                raise ValueError("Hub resolver changed the requested revision")
        except Exception as error:
            failures.append(_failure(str(hub), dataset, revision, "resolve", error))
            continue
        identity = {
            "schema_version": 2,
            "acquisition_policy_version": "dataset-runtime-v1",
            "hub": str(hub),
            "hub_priority": list(hub_priority),
            "dataset": dataset,
            "subset": source.get("subset"),
            "split": source["split"],
            "requested_revision": revision,
            "resolved_revision": evidence.resolved_revision,
            "license": evidence.license,
        }
        identity_digest = hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        try:
            namespace = _confined(
                cache_root,
                cache_root / str(hub) / redacted_identity(dataset) / identity_digest,
                kind="cache namespace",
            )
            cached, cache_failures = _verified_cache(cache_root, namespace, identity)
            failures.extend(
                _failure(str(hub), dataset, revision, "cache-verify", error_type)
                for error_type in cache_failures
            )
            if cached is not None:
                return cached
        except (OSError, ValueError, json.JSONDecodeError) as error:
            failures.append(_failure(str(hub), dataset, revision, "cache-namespace", error))
            continue
        temporary = _attempt_directory(
            cache_root, Path(tempfile.mkdtemp(prefix="dataset-", dir=cache_root))
        )
        try:
            try:
                stage = "download"
                resolved_source = dict(source)
                resolved_source["resolved_revision"] = evidence.resolved_revision
                downloaded_revision = _DOWNLOADERS[str(hub)](resolved_source, temporary)
                stage = "verify"
                if downloaded_revision != evidence.resolved_revision:
                    raise ValueError("downloaded revision does not match resolved revision")
                data_path = temporary / "data.jsonl"
                if data_path.is_symlink() or not data_path.is_file():
                    raise ValueError("download did not produce data.jsonl")
                sha256 = _file_hash(data_path)
                manifest = identity | {"sha256": sha256}
                stage = "manifest"
                (temporary / ".resource-manifest.json").write_text(
                    json.dumps(manifest, sort_keys=True, separators=(",", ":")),
                    encoding="utf-8",
                )
                stage = "publish"
                namespace.mkdir(parents=True, exist_ok=True)
                _attempt_directory(cache_root, namespace)
                destination = next(
                    candidate
                    for suffix in itertools.count()
                    if not (
                        candidate := _confined(
                            cache_root,
                            namespace / (sha256 if not suffix else f"{sha256}-{suffix}"),
                            kind="generation destination",
                        )
                    ).exists()
                )
                os.replace(temporary, destination)
                return CachedHubDataset(
                    destination / "data.jsonl",
                    destination / ".resource-manifest.json",
                    str(hub),
                    evidence.resolved_revision,
                    sha256,
                )
            except Exception as error:
                failures.append(_failure(str(hub), dataset, revision, stage, error))
        finally:
            _cleanup_attempt(cache_root, temporary)
    raise ValueError("dataset download failed: " + "; ".join(failures))


def _cache_root(source: Mapping[str, object]) -> Path:
    if configured := source.get("cache_dir"):
        return Path(str(configured)).expanduser().resolve()
    if configured := os.getenv("PERF_RESOURCE_CACHE"):
        return Path(configured).expanduser().resolve() / "datasets"
    return Path(__file__).resolve().parents[3] / "repository" / "datasets" / "runtime-cache"


def _verified_cache(
    cache_root: Path, namespace: Path, identity: Mapping[str, object]
) -> tuple[CachedHubDataset | None, tuple[str, ...]]:
    if not namespace.exists():
        return None, ()
    if namespace.is_symlink() or not _confined(
        cache_root, namespace, kind="cache namespace"
    ).is_dir():
        raise ValueError("dataset cache namespace is not a confined directory")
    selected, failures = None, set()
    with os.scandir(namespace) as entries:
        for entry in entries:
            if not entry.is_dir(follow_symlinks=False):
                continue
            try:
                generation = _confined(
                    cache_root, Path(entry.path), kind="cached generation"
                )
                manifest_path = generation / ".resource-manifest.json"
                data_path = generation / "data.jsonl"
                if (
                    manifest_path.is_symlink()
                    or data_path.is_symlink()
                    or not manifest_path.is_file()
                    or not data_path.is_file()
                ):
                    raise ValueError("cached dataset is incomplete")
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(manifest, dict) or any(
                    manifest.get(key) != value for key, value in identity.items()
                ):
                    raise ValueError("resource manifest identity mismatch")
                sha256 = _file_hash(data_path)
                if manifest.get("sha256") != sha256:
                    raise ValueError("resource content hash mismatch")
                candidate = CachedHubDataset(
                    data_path,
                    manifest_path,
                    str(identity["hub"]),
                    str(manifest["resolved_revision"]),
                    sha256,
                )
                if selected is None or generation.name < selected.data_path.parent.name:
                    selected = candidate
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                failures.add(type(error).__name__)
    return selected, tuple(sorted(failures))


def _confined(cache_root: Path, path: Path, *, kind: str) -> Path:
    if not path.resolve().is_relative_to(cache_root.resolve()):
        raise ValueError(f"dataset {kind} is outside Runtime Artifact Cache")
    return path


def _attempt_directory(cache_root: Path, path: Path) -> Path:
    if path.is_symlink() or not _confined(
        cache_root, path, kind="temporary directory"
    ).is_dir():
        raise ValueError("dataset temporary directory is not a confined directory")
    return path


def _cleanup_attempt(cache_root: Path, temporary: Path) -> None:
    try:
        shutil.rmtree(_attempt_directory(cache_root, temporary))
    except (OSError, ValueError):
        return


def _download_huggingface(source: Mapping[str, object], destination: Path) -> str:
    try:
        from datasets import load_dataset
    except ImportError as error:
        raise RuntimeError("HuggingFace dataset support is not installed") from error
    dataset = str(source["dataset"])
    resolved = str(source["resolved_revision"])
    options = {"split": source["split"], "revision": resolved, "streaming": True}
    subset = source.get("subset")
    rows = (
        load_dataset(
            dataset, str(subset), cache_dir=str(destination / "huggingface-cache"), **options
        )
        if subset is not None
        else load_dataset(dataset, cache_dir=str(destination / "huggingface-cache"), **options)
    )
    _write_jsonl(rows, destination / "data.jsonl")
    shutil.rmtree(destination / "huggingface-cache", ignore_errors=True)
    return resolved


def _download_modelscope(source: Mapping[str, object], destination: Path) -> str:
    try:
        from modelscope.msdatasets import MsDataset
    except ImportError as error:
        raise RuntimeError("modelscope package is not installed") from error
    options = {
        "subset_name": source.get("subset"),
        "split": source["split"],
        "version": source["resolved_revision"],
        "cache_dir": str(destination / "modelscope-cache"),
    }
    rows = MsDataset.load(
        str(source["dataset"]),
        **{key: value for key, value in options.items() if value is not None},
    )
    _write_jsonl(rows, destination / "data.jsonl")
    shutil.rmtree(destination / "modelscope-cache", ignore_errors=True)
    return str(source["resolved_revision"])


def _resolve_huggingface_revision(
    repository: str, requested_revision: str
) -> ResolvedHubRevision:
    try:
        from huggingface_hub import HfApi
    except ImportError as error:
        raise RuntimeError("HuggingFace dataset support is not installed") from error
    metadata = HfApi().dataset_info(repo_id=repository, revision=requested_revision)
    return revision_evidence(
        requested_revision,
        getattr(metadata, "sha", None),
        hub_license(metadata),
    )


def _resolve_modelscope_revision(
    repository: str, requested_revision: str
) -> ResolvedHubRevision:
    try:
        from modelscope.hub.api import HubApi
    except ImportError as error:
        raise RuntimeError("modelscope package is not installed") from error
    metadata = HubApi().get_dataset_info(repository, revision=requested_revision)
    return modelscope_revision_evidence(requested_revision, metadata)


def _write_jsonl(rows: Iterable[object], destination: Path) -> None:
    with destination.open("xb") as stream:
        for index, row in enumerate(rows, start=1):
            value = row.to_dict() if hasattr(row, "to_dict") else row
            try:
                encoded = json.dumps(
                    value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            except (TypeError, ValueError) as error:
                raise ValueError(f"dataset row {index} is not JSON serializable") from error
            stream.write(encoded + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _failure(
    hub: str, repo: str, revision: str, stage: str, error: Exception | str
) -> str:
    error_type = error if isinstance(error, str) else type(error).__name__
    return (
        f"hub={hub} repo_identity={redacted_identity(repo)} "
        f"requested_revision_identity={redacted_identity(revision)} "
        f"stage={stage} error={error_type}"
    )


_DOWNLOADERS: dict[str, Callable[[Mapping[str, object], Path], str]] = {
    "modelscope": _download_modelscope,
    "huggingface": _download_huggingface,
}
_REVISION_RESOLVERS: dict[
    str, Callable[[str, str], ResolvedHubRevision]
] = {
    "modelscope": _resolve_modelscope_revision,
    "huggingface": _resolve_huggingface_revision,
}
