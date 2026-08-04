# Dataset-specific Runtime Artifact adapter and streaming Hub ports.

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
    _require_dependency,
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
        if hub == "huggingface":
            HfApi = _require_dependency(
                "huggingface_hub", "HuggingFace dataset support is not installed"
            ).HfApi
            metadata = HfApi().dataset_info(
                repo_id=request.resource_id, revision=request.requested_revision
            )
            return revision_evidence(
                request.requested_revision, getattr(metadata, "sha", None), hub_license(metadata)
            )
        if hub == "modelscope":
            HubApi = _require_dependency(
                "modelscope.hub.api", "modelscope package is not installed"
            ).HubApi
            metadata = HubApi().get_dataset_info(
                request.resource_id, revision=request.requested_revision
            )
            return modelscope_revision_evidence(request.requested_revision, metadata)
        raise KeyError(hub)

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
        source = {**self.source, "resolved_revision": evidence.resolved_revision}
        if hub == "huggingface":
            load_dataset = _require_dependency(
                "datasets", "HuggingFace dataset support is not installed"
            ).load_dataset
            options = {
                "split": source["split"],
                "revision": evidence.resolved_revision,
                "streaming": True,
            }
            subset = source.get("subset")
            rows = load_dataset(
                request.resource_id,
                *(() if subset is None else (str(subset),)),
                cache_dir=str(destination / "huggingface-cache"),
                **options,
            )
            sdk_cache = destination / "huggingface-cache"
        elif hub == "modelscope":
            MsDataset = _require_dependency(
                "modelscope.msdatasets", "modelscope package is not installed"
            ).MsDataset
            options = {
                "subset_name": source.get("subset"),
                "split": source["split"],
                "version": evidence.resolved_revision,
                "cache_dir": str(destination / "modelscope-cache"),
            }
            rows = MsDataset.load(
                request.resource_id,
                **{key: value for key, value in options.items() if value is not None},
            )
            sdk_cache = destination / "modelscope-cache"
        else:
            raise KeyError(hub)
        _write_jsonl(rows, destination / "data.jsonl")
        shutil.rmtree(sdk_cache, ignore_errors=True)
        return DownloadedArtifact(destination, evidence.resolved_revision)

    def verify(
        self,
        attempt_root: Path,
        artifact_root: Path,
    ) -> str:
        if artifact_root.is_symlink() or not artifact_root.resolve().is_relative_to(
            attempt_root.resolve()
        ):
            raise ValueError("dataset artifact is outside the acquisition attempt")
        data_path = artifact_root / "data.jsonl"
        if data_path.is_symlink() or not data_path.is_file():
            raise ValueError("download did not produce a regular data.jsonl")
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
