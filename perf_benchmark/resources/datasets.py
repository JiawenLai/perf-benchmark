"""Dataset-specific Runtime Artifact adapter and streaming Hub ports."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterable, Mapping
from pathlib import Path

from perf_benchmark.core.resource_identity import (
    ResolvedHubRevision,
    hub_license,
    modelscope_revision_evidence,
    revision_evidence,
)
from perf_benchmark.resources.artifacts import (
    DownloadedArtifact,
    RuntimeArtifactAcquirer,
    RuntimeArtifactReceipt,
    RuntimeArtifactRequest,
)

_RESOURCE_MANIFEST = ".resource-manifest.json"


class DatasetArtifactAdapter:
    kind = "dataset"
    policy_version = "dataset-runtime-v1"

    def __init__(self, source: Mapping[str, object]) -> None:
        self.source = dict(source)

    def resolve(
        self, hub: str, request: RuntimeArtifactRequest
    ) -> ResolvedHubRevision:
        return _REVISION_RESOLVERS[hub](
            request.resource_id, request.requested_revision
        )

    def identity(
        self, request: RuntimeArtifactRequest, evidence: ResolvedHubRevision
    ) -> Mapping[str, object]:
        return {
            "dataset": request.resource_id,
            "subset": self.source.get("subset"),
            "split": self.source["split"],
        }

    def download(
        self,
        hub: str,
        request: RuntimeArtifactRequest,
        evidence: ResolvedHubRevision,
        destination: Path,
    ) -> DownloadedArtifact:
        resolved_source = {
            **self.source,
            "resolved_revision": evidence.resolved_revision,
        }
        downloaded_revision = _DOWNLOADERS[hub](resolved_source, destination)
        return DownloadedArtifact(destination, downloaded_revision)

    def verify(
        self,
        attempt_root: Path,
        artifact_root: Path,
        *,
        publishable: bool,
    ) -> str:
        if artifact_root.is_symlink() or not artifact_root.resolve().is_relative_to(
            attempt_root.resolve()
        ):
            raise ValueError("dataset artifact is outside the acquisition attempt")
        data_path = artifact_root / "data.jsonl"
        if data_path.is_symlink() or not data_path.is_file():
            raise ValueError("download did not produce a regular data.jsonl")
        if publishable:
            allowed = {"data.jsonl", _RESOURCE_MANIFEST}
            if any(path.name not in allowed for path in artifact_root.iterdir()):
                raise ValueError("dataset artifact contains unexpected publication files")
        return _file_hash(data_path)

    @staticmethod
    def consumption_path(published_root: Path) -> Path:
        return published_root / "data.jsonl"


def acquire_dataset_artifact(
    source: Mapping[str, object],
) -> RuntimeArtifactReceipt:
    cache_root = (
        Path(str(configured)).expanduser().resolve()
        if (configured := source.get("cache_dir"))
        else Path(configured).expanduser().resolve() / "datasets"
        if (configured := os.getenv("PERF_RESOURCE_CACHE"))
        else Path(__file__).resolve().parents[2]
        / "repository"
        / "datasets"
        / "runtime-cache"
    )
    request = RuntimeArtifactRequest(
        kind="dataset",
        resource_id=str(source["dataset"]),
        requested_revision=str(source["revision"]),
        hubs=tuple(str(hub) for hub in source.get("hub_priority") or ("modelscope", "huggingface")),
        cache_root=cache_root,
    )
    return RuntimeArtifactAcquirer(DatasetArtifactAdapter(source)).acquire(request)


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


_DOWNLOADERS = {
    "modelscope": _download_modelscope,
    "huggingface": _download_huggingface,
}
_REVISION_RESOLVERS = {
    "modelscope": _resolve_modelscope_revision,
    "huggingface": _resolve_huggingface_revision,
}
