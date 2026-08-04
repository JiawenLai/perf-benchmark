"""Stable, immutable, and redacted error facts for cross-layer boundaries."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "authorization",
        "cookie",
        "hmac_key",
        "password",
        "secret",
        "token",
    }
)
_TRUNCATION = "..."


def _safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                str(key): _safe(item)
                for key, item in value.items()
                if str(key).lower() not in _SENSITIVE_KEYS
            }
        )
    if isinstance(value, (list, tuple)):
        return tuple(_safe(item) for item in value[:32])
    if isinstance(value, (str, bytes)):
        text = value.decode(errors="replace") if isinstance(value, bytes) else value
        return text[:512] + _TRUNCATION * (len(text) > 512)
    return value


@dataclass(frozen=True, slots=True)
class ErrorFacts:
    code: str
    stage: str
    retryable: bool = False
    fallback: str | None = None
    context: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))


class BenchmarkError(Exception):
    default_code = "benchmark_error"
    default_stage = "unknown"

    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        stage: str | None = None,
        retryable: bool = False,
        fallback: str | None = None,
        context: Mapping[str, Any] | None = None,
        cause: BaseException | None = None,
    ) -> None:
        self.facts = ErrorFacts(
            code or self.default_code,
            stage or self.default_stage,
            retryable,
            fallback,
            _safe(context or {}),
        )
        super().__init__(message or self.facts.code)
        if cause is not None:
            self.__cause__ = cause

    @property
    def code(self) -> str:
        return self.facts.code

    @property
    def stage(self) -> str:
        return self.facts.stage

    @property
    def retryable(self) -> bool:
        return self.facts.retryable

    @property
    def fallback(self) -> str | None:
        return self.facts.fallback

    @property
    def context(self) -> Mapping[str, Any]:
        return self.facts.context


class ConfigurationError(BenchmarkError):
    default_code = "configuration_error"
    default_stage = "configuration"


class ResourceAcquisitionError(BenchmarkError, ValueError):
    default_code = "resource_acquisition_error"
    default_stage = "acquisition"


class ResourceRevisionError(ResourceAcquisitionError):
    default_code = "resource_revision_error"


class ResourceCacheIntegrityError(ResourceAcquisitionError):
    default_code = "resource_cache_integrity_error"


class ResourcePublicationError(ResourceAcquisitionError):
    default_code = "resource_publication_error"


class DatasetPreparationError(BenchmarkError):
    default_code = "dataset_preparation_error"
    default_stage = "dataset_preparation"


class DatasetStorageLimitError(DatasetPreparationError):
    default_code = "dataset_storage_limit_error"


class LifecycleCleanupError(BenchmarkError):
    default_code = "lifecycle_cleanup_error"
    default_stage = "cleanup"


class RunProvenanceError(BenchmarkError, ValueError):
    default_code = "run_provenance_error"
    default_stage = "provenance"


class ResumeIdentityMismatchError(RunProvenanceError):
    default_code = "resume_identity_mismatch"


class ProtocolError(BenchmarkError):
    default_code = "protocol_error"
    default_stage = "protocol"


class SSEFramingError(ProtocolError):
    default_code = "sse_framing_error"
    default_stage = "sse_framing"


class PersistenceError(BenchmarkError):
    default_code = "persistence_error"
    default_stage = "persistence"


@dataclass(frozen=True, slots=True)
class AcquisitionAttempt:
    hub: str
    stage: str
    code: str
    fallback: str | None = None
    context: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "context", _safe(self.context))

    def as_dict(self) -> Mapping[str, Any]:
        return MappingProxyType(
            {
                "hub": self.hub,
                "stage": self.stage,
                "code": self.code,
                "fallback": self.fallback,
                "context": self.context,
            }
        )


class ResourceAttemptsError(ResourceAcquisitionError):
    default_code = "resource_attempts_failed"

    def __init__(
        self,
        attempts: tuple[AcquisitionAttempt, ...],
        *,
        resource_kind: str = "resource",
    ) -> None:
        self.attempts = tuple(attempts)
        details = "; ".join(
            f"hub={item.hub} "
            f"repo_identity={item.context.get('resource_identity', 'unknown')} "
            "requested_revision_identity="
            f"{item.context.get('requested_revision_identity', 'unknown')} "
            f"stage={item.stage} error={item.code}"
            for item in attempts
        )
        super().__init__(
            f"{resource_kind} download failed: {details}",
            context={"attempts": tuple(item.as_dict() for item in attempts)},
        )
