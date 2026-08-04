"""Verified, confined, and atomically published Runtime Artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from perf_benchmark.core.errors import (
    AcquisitionAttempt,
    ResourceAcquisitionError,
    ResourceAttemptsError,
)
from perf_benchmark.core.resource_identity import (
    ResolvedHubRevision,
    redacted_identity,
    revision_evidence,
)

_MANIFEST_NAME = ".resource-manifest.json"
_MAX_MANIFEST_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class RuntimeArtifactRequest:
    kind: str
    resource_id: str
    requested_revision: str
    hubs: tuple[str, ...] = ("modelscope", "huggingface")
    cache_root: Path = Path(".perf-benchmark-runtime-cache")


@dataclass(frozen=True, slots=True)
class DownloadedArtifact:
    path: Path
    resolved_revision: str


@dataclass(frozen=True, slots=True)
class RuntimeArtifactReceipt:
    kind: str
    resource_id: str
    hub: str
    requested_revision: str
    resolved_revision: str
    content_fingerprint: str
    path: Path
    identity: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    attempts: tuple[AcquisitionAttempt, ...] = field(default=(), compare=False)
    reused: bool = field(default=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "identity", _freeze(self.identity))
        object.__setattr__(self, "attempts", tuple(self.attempts))


class RuntimeArtifactAdapter(Protocol):
    kind: str
    policy_version: str

    def resolve(
        self, hub: str, request: RuntimeArtifactRequest
    ) -> ResolvedHubRevision: ...

    def identity(
        self, request: RuntimeArtifactRequest, evidence: ResolvedHubRevision
    ) -> Mapping[str, Any]: ...

    def download(
        self,
        hub: str,
        request: RuntimeArtifactRequest,
        evidence: ResolvedHubRevision,
        destination: Path,
    ) -> DownloadedArtifact: ...

    def verify(
        self,
        attempt_root: Path,
        artifact_root: Path,
        *,
        publishable: bool,
    ) -> str: ...

    def consumption_path(self, published_root: Path) -> Path: ...


class RuntimeArtifactAcquirer:
    """Own the complete lifecycle shared by resource-specific adapters."""

    def __init__(self, adapter: RuntimeArtifactAdapter) -> None:
        self._adapter = adapter

    def acquire(self, request: RuntimeArtifactRequest) -> RuntimeArtifactReceipt:
        if request.kind != self._adapter.kind:
            raise ResourceAcquisitionError(
                "Runtime Artifact adapter kind mismatch",
                code="resource_adapter_mismatch",
                stage="configuration",
                context={"requested_kind": request.kind, "adapter_kind": self._adapter.kind},
            )
        cache_root = self._cache_root(request)
        attempts: list[AcquisitionAttempt] = []
        for hub_index, hub in enumerate(request.hubs):
            fallback = "next-hub" if hub_index + 1 < len(request.hubs) else None
            try:
                evidence = self._resolve(hub, request)
            except Exception as error:
                attempts.append(self._attempt(request, hub, "resolve", error, fallback))
                continue
            try:
                identity = self._identity(request, hub, evidence)
            except Exception as error:
                attempts.append(self._attempt(request, hub, "identity", error, fallback))
                continue
            try:
                namespace = self._namespace(cache_root, hub, identity)
            except Exception as error:
                attempts.append(
                    self._attempt(request, hub, "cache-namespace", error, fallback)
                )
                continue
            try:
                cached, failures = self._verified_cache(
                    request, cache_root, namespace, identity
                )
            except Exception as error:
                attempts.append(
                    self._attempt(request, hub, "cache-verify", error, fallback)
                )
                continue
            attempts.extend(failures)
            if cached is not None:
                return self._receipt(
                    request, hub, evidence, identity, cached[0], cached[1], attempts, True
                )
            temporary: Path | None = None
            try:
                temporary = self._temporary(cache_root, request.kind)
            except Exception as error:
                attempts.append(
                    self._attempt(request, hub, "attempt-create", error, fallback)
                )
                continue
            try:
                try:
                    stage = "download"
                    downloaded = self._adapter.download(hub, request, evidence, temporary)
                    stage = "verify"
                    if downloaded.resolved_revision != evidence.resolved_revision:
                        raise ValueError(
                            "downloaded revision does not match resolved revision"
                        )
                    self._attempt_directory(cache_root, temporary)
                    source = self._confined(
                        temporary, downloaded.path, kind="downloaded resource"
                    )
                    if source.is_symlink() or not source.is_dir():
                        raise ValueError("downloaded resource is not a confined directory")
                    self._adapter.verify(temporary, source, publishable=False)
                    if source.resolve() != temporary.resolve():
                        copied = temporary / "artifact"
                        shutil.copytree(source, copied)
                        source = copied
                    fingerprint = self._adapter.verify(
                        temporary, source, publishable=True
                    )
                    stage = "manifest"
                    self._write_manifest(source, identity, fingerprint)
                    stage = "publish"
                    published = self._publish(cache_root, namespace, source, fingerprint)
                    return self._receipt(
                        request,
                        hub,
                        evidence,
                        identity,
                        published,
                        fingerprint,
                        attempts,
                        False,
                    )
                except Exception as error:
                    attempts.append(self._attempt(request, hub, stage, error, fallback))
            finally:
                self._cleanup_attempt(cache_root, temporary)
        raise ResourceAttemptsError(tuple(attempts), resource_kind=request.kind)

    @staticmethod
    def _cache_root(request: RuntimeArtifactRequest) -> Path:
        try:
            root = request.cache_root.expanduser().resolve()
            root.mkdir(parents=True, exist_ok=True)
            if root.is_symlink() or not root.is_dir():
                raise ValueError("Runtime Artifact Cache root is not a directory")
            return root
        except (OSError, ValueError) as error:
            raise ResourceAcquisitionError(
                "Runtime Artifact Cache creation failed",
                stage="cache-create",
                cause=error,
            ) from error

    def _resolve(
        self, hub: str, request: RuntimeArtifactRequest
    ) -> ResolvedHubRevision:
        evidence = self._adapter.resolve(hub, request)
        if evidence.requested_revision != request.requested_revision:
            raise ValueError("Hub resolver changed the requested revision")
        return revision_evidence(
            request.requested_revision,
            evidence.resolved_revision,
            evidence.license,
        )

    def _identity(
        self,
        request: RuntimeArtifactRequest,
        hub: str,
        evidence: ResolvedHubRevision,
    ) -> dict[str, Any]:
        return {
            "schema_version": 2,
            "acquisition_policy_version": self._adapter.policy_version,
            "artifact_kind": request.kind,
            "hub": hub,
            "hub_priority": list(request.hubs),
            "resource_id": request.resource_id,
            "requested_revision": request.requested_revision,
            "resolved_revision": evidence.resolved_revision,
            "license": evidence.license,
            **self._adapter.identity(request, evidence),
        }

    def _namespace(
        self, cache_root: Path, hub: str, identity: Mapping[str, Any]
    ) -> Path:
        digest = hashlib.sha256(_canonical_json(identity).encode()).hexdigest()
        namespace = self._confined(
            cache_root, cache_root / hub / digest, kind="cache namespace"
        )
        if namespace.exists() and (namespace.is_symlink() or not namespace.is_dir()):
            raise ValueError("Runtime Artifact cache namespace is not a directory")
        return namespace

    def _verified_cache(
        self,
        request: RuntimeArtifactRequest,
        cache_root: Path,
        namespace: Path,
        identity: Mapping[str, Any],
    ) -> tuple[tuple[Path, str] | None, tuple[AcquisitionAttempt, ...]]:
        if not namespace.exists():
            return None, ()
        selected: tuple[Path, str] | None = None
        failure: AcquisitionAttempt | None = None
        with os.scandir(namespace) as entries:
            for entry in entries:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                try:
                    generation = self._confined(
                        cache_root, Path(entry.path), kind="cached generation"
                    )
                    manifest = self._read_manifest(generation)
                    if any(manifest.get(key) != value for key, value in identity.items()):
                        raise ValueError("resource manifest identity mismatch")
                    fingerprint = self._adapter.verify(
                        generation, generation, publishable=True
                    )
                    if manifest.get("sha256") != fingerprint:
                        raise ValueError("resource content fingerprint mismatch")
                    if selected is None or generation.name < selected[0].name:
                        selected = (generation, fingerprint)
                except Exception as error:
                    failure = failure or self._attempt(
                        request,
                        str(identity["hub"]),
                        "cache-verify",
                        error,
                        "reacquire",
                    )
        return selected, (() if failure is None else (failure,))

    @staticmethod
    def _read_manifest(generation: Path) -> Mapping[str, Any]:
        manifest_path = generation / _MANIFEST_NAME
        if (
            manifest_path.is_symlink()
            or not manifest_path.is_file()
            or manifest_path.stat().st_size > _MAX_MANIFEST_BYTES
        ):
            raise ValueError("Runtime Artifact manifest is missing or invalid")
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or "sha256" not in value:
            raise ValueError("Runtime Artifact manifest must contain an object identity")
        return value

    @staticmethod
    def _write_manifest(
        source: Path, identity: Mapping[str, Any], fingerprint: str
    ) -> None:
        manifest_path = source / _MANIFEST_NAME
        if manifest_path.exists() or manifest_path.is_symlink():
            raise ValueError("downloaded resource contains a reserved manifest")
        with manifest_path.open("x", encoding="utf-8") as stream:
            stream.write(_canonical_json({**identity, "sha256": fingerprint}))
            stream.flush()
            os.fsync(stream.fileno())

    def _publish(
        self, cache_root: Path, namespace: Path, source: Path, fingerprint: str
    ) -> Path:
        namespace.mkdir(parents=True, exist_ok=True)
        if namespace.is_symlink() or not self._confined(
            cache_root, namespace, kind="cache namespace"
        ).is_dir():
            raise ValueError("Runtime Artifact cache namespace is not confined")
        destination = self._confined(
            cache_root,
            namespace / f"{fingerprint}-{uuid.uuid4().hex}",
            kind="generation destination",
        )
        os.replace(source, destination)
        directory_fd = os.open(namespace, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return destination

    def _receipt(
        self,
        request: RuntimeArtifactRequest,
        hub: str,
        evidence: ResolvedHubRevision,
        identity: Mapping[str, Any],
        published_root: Path,
        fingerprint: str,
        attempts: list[AcquisitionAttempt],
        reused: bool,
    ) -> RuntimeArtifactReceipt:
        path = self._adapter.consumption_path(published_root)
        if path.is_symlink() or not self._confined(
            published_root, path, kind="resource consumption path"
        ).exists():
            raise ValueError("Runtime Artifact consumption path is invalid")
        return RuntimeArtifactReceipt(
            request.kind,
            request.resource_id,
            hub,
            request.requested_revision,
            evidence.resolved_revision,
            fingerprint,
            path,
            identity,
            tuple(attempts),
            reused,
        )

    @staticmethod
    def _confined(root: Path, path: Path, *, kind: str) -> Path:
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"{kind} is outside Runtime Artifact Cache")
        return path

    def _temporary(self, cache_root: Path, kind: str) -> Path:
        return self._attempt_directory(
            cache_root, Path(tempfile.mkdtemp(prefix=f"{kind}-", dir=cache_root))
        )

    def _attempt_directory(self, cache_root: Path, path: Path) -> Path:
        if path.is_symlink() or not self._confined(
            cache_root, path, kind="temporary directory"
        ).is_dir():
            raise ValueError("Runtime Artifact temporary directory is not confined")
        return path

    def _cleanup_attempt(self, cache_root: Path, temporary: Path | None) -> None:
        if temporary is None:
            return
        try:
            if temporary.is_symlink():
                self._confined(
                    cache_root, temporary.parent, kind="temporary directory parent"
                )
                temporary.unlink(missing_ok=True)
            elif temporary.exists():
                shutil.rmtree(self._attempt_directory(cache_root, temporary))
        except (OSError, ValueError):
            return

    @staticmethod
    def _attempt(
        request: RuntimeArtifactRequest,
        hub: str,
        stage: str,
        error: Exception,
        fallback: str | None,
    ) -> AcquisitionAttempt:
        facts = getattr(error, "facts", None)
        return AcquisitionAttempt(
            hub,
            getattr(facts, "stage", stage),
            getattr(facts, "code", type(error).__name__),
            fallback,
            {
                "resource_identity": redacted_identity(request.resource_id),
                "requested_revision_identity": redacted_identity(
                    request.requested_revision
                ),
                **dict(getattr(facts, "context", {})),
            },
        )


def _canonical_json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value
