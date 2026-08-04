# Tokenizer-specific Runtime Artifact adapter and Hub ports.

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from perf_benchmark.core.resource_identity import (
    ResolvedHubRevision,
    hub_license,
    modelscope_revision_evidence,
    revision_evidence,
)
from perf_benchmark.datasets.tokenization.repository import verified_fingerprint
from perf_benchmark.resources.artifacts import (
    DownloadedArtifact,
    RuntimeArtifactAcquirer,
    RuntimeArtifactReceipt,
    RuntimeArtifactRequest,
    _require_dependency,
)

_RESOURCE_MANIFEST = ".resource-manifest.json"
_REMOTE_FILES = (
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
    "vocab.json",
    "merges.txt",
    "spiece.model",
    "sentencepiece.bpe.model",
    "tiktoken.model",
    "chat_template.jinja",
    "*.model",
    "LICENSE*",
    "NOTICE*",
)


class TokenizerArtifactAdapter:
    kind = "tokenizer"
    policy_version = "tokenizer-runtime-v1"

    def __init__(self, *, trust_remote_code: bool) -> None:
        self.trust_remote_code = trust_remote_code
        self.allow_patterns = _REMOTE_FILES + (("*.py",) if trust_remote_code else ())

    def resolve(
        self, hub: str, request: RuntimeArtifactRequest
    ) -> ResolvedHubRevision:
        if hub == "huggingface":
            HfApi = _require_dependency(
                "huggingface_hub", "huggingface_hub package is not installed"
            ).HfApi
            metadata = HfApi().model_info(
                repo_id=request.resource_id, revision=request.requested_revision
            )
            return revision_evidence(
                request.requested_revision, getattr(metadata, "sha", None), hub_license(metadata)
            )
        if hub == "modelscope":
            HubApi = _require_dependency(
                "modelscope.hub.api", "modelscope package is not installed"
            ).HubApi
            metadata = HubApi().get_model(
                request.resource_id, revision=request.requested_revision
            )
            return modelscope_revision_evidence(request.requested_revision, metadata)
        raise KeyError(hub)

    def identity(
        self, request: RuntimeArtifactRequest, evidence: ResolvedHubRevision
    ) -> Mapping[str, object]:
        return {
            "repo_id": request.resource_id,
            "trust_remote_code": self.trust_remote_code,
            "allow_patterns": list(self.allow_patterns),
        }

    def download(
        self,
        hub: str,
        request: RuntimeArtifactRequest,
        evidence: ResolvedHubRevision,
        destination: Path,
    ) -> DownloadedArtifact:
        if hub == "huggingface":
            snapshot_download = _require_dependency(
                "huggingface_hub", "huggingface_hub package is not installed"
            ).snapshot_download
            path = snapshot_download(
                repo_id=request.resource_id,
                revision=evidence.resolved_revision,
                cache_dir=str(destination),
                allow_patterns=list(self.allow_patterns),
            )
        elif hub == "modelscope":
            snapshot_download = _require_dependency(
                "modelscope", "modelscope package is not installed"
            ).snapshot_download
            path = snapshot_download(
                request.resource_id,
                revision=evidence.resolved_revision,
                cache_dir=str(destination),
                allow_file_pattern=list(self.allow_patterns),
            )
        else:
            raise KeyError(hub)
        return DownloadedArtifact(Path(path), evidence.resolved_revision)

    def verify(
        self,
        attempt_root: Path,
        artifact_root: Path,
    ) -> str:
        _verify_selected_files(
            attempt_root,
            artifact_root,
            self.allow_patterns,
        )
        return verified_fingerprint(artifact_root, None)

    @staticmethod
    def consumption_path(published_root: Path) -> Path:
        return published_root


def acquire_tokenizer_artifact(
    config,
    model_id: str,
    repository_root: Path | None = None,
) -> RuntimeArtifactReceipt:
    cache_root = (
        config.cache_dir.expanduser().resolve()
        if config.cache_dir is not None
        else Path(value).expanduser().resolve() / "tokenizer"
        if (value := os.getenv("PERF_RESOURCE_CACHE"))
        else (
            repository_root
            or Path(__file__).resolve().parents[2] / "repository" / "tokenizer"
        )
        / "runtime-cache"
    )
    request = RuntimeArtifactRequest(
        kind="tokenizer",
        resource_id=model_id,
        requested_revision=config.revision,
        hubs=tuple(config.hub_priority),
        cache_root=cache_root,
    )
    return RuntimeArtifactAcquirer(
        TokenizerArtifactAdapter(trust_remote_code=config.trust_remote_code)
    ).acquire(request)


def _verify_selected_files(
    attempt_root: Path,
    source: Path,
    patterns: tuple[str, ...],
) -> None:
    if source.is_symlink() or not source.resolve().is_relative_to(
        attempt_root.resolve()
    ) or not source.is_dir():
        raise ValueError("download returned a resource outside the attempt directory")
    for path in source.rglob("*"):
        if path.is_symlink() or not path.resolve().is_relative_to(attempt_root.resolve()):
            raise ValueError("download returned a symlink or external file")
        if path.is_dir() or path.name == _RESOURCE_MANIFEST:
            continue
        if not any(path.relative_to(source).match(pattern) for pattern in patterns):
            raise ValueError("download returned a file outside the selected file policy")
