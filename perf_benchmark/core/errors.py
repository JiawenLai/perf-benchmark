"""Stable, redacted error facts for cross-layer boundaries."""
from dataclasses import dataclass
from typing import Any, Mapping

def _safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _safe(v) for k, v in value.items() if str(k).lower() not in {"api_key", "authorization", "password", "secret", "token"}}
    if isinstance(value, (list, tuple)):
        return tuple(_safe(v) for v in value[:32])
    if isinstance(value, (str, bytes)):
        text = value.decode(errors="replace") if isinstance(value, bytes) else value
        return text[:512] + ("…" if len(text) > 512 else "")
    return value

@dataclass(frozen=True, slots=True)
class ErrorFacts:
    code: str
    stage: str
    retryable: bool = False
    fallback: str | None = None
    context: Mapping[str, Any] = ()

class BenchmarkError(Exception):
    default_code, default_stage = "benchmark_error", "unknown"
    def __init__(self, message: str = "", *, code: str | None = None, stage: str | None = None, retryable: bool = False, fallback: str | None = None, context: Mapping[str, Any] | None = None, cause: BaseException | None = None) -> None:
        self.facts = ErrorFacts(code or self.default_code, stage or self.default_stage, retryable, fallback, _safe(context or {}))
        super().__init__(message or self.facts.code)
        if cause is not None:
            self.__cause__ = cause
    code = property(lambda self: self.facts.code)
    stage = property(lambda self: self.facts.stage)
    retryable = property(lambda self: self.facts.retryable)
    fallback = property(lambda self: self.facts.fallback)
    context = property(lambda self: self.facts.context)

class ConfigurationError(BenchmarkError):
    default_code, default_stage = "configuration_error", "configuration"
class ResourceAcquisitionError(BenchmarkError):
    default_code, default_stage = "resource_acquisition_error", "acquisition"
class ResourceRevisionError(ResourceAcquisitionError):
    default_code = "resource_revision_error"
class ResourceCacheIntegrityError(ResourceAcquisitionError):
    default_code = "resource_cache_integrity_error"
class ResourcePublicationError(ResourceAcquisitionError):
    default_code = "resource_publication_error"
class DatasetPreparationError(BenchmarkError):
    default_code, default_stage = "dataset_preparation_error", "dataset_preparation"
class DatasetStorageLimitError(DatasetPreparationError):
    default_code = "dataset_storage_limit_error"
class LifecycleCleanupError(BenchmarkError):
    default_code, default_stage = "lifecycle_cleanup_error", "cleanup"
class RunProvenanceError(BenchmarkError):
    default_code, default_stage = "run_provenance_error", "provenance"
class ResumeIdentityMismatchError(RunProvenanceError):
    default_code = "resume_identity_mismatch"
class ProtocolError(BenchmarkError):
    default_code, default_stage = "protocol_error", "protocol"
class SSEFramingError(ProtocolError):
    default_code = "sse_framing_error"
class PersistenceError(BenchmarkError):
    default_code, default_stage = "persistence_error", "persistence"

@dataclass(frozen=True, slots=True)
class AcquisitionAttempt:
    hub: str
    stage: str
    code: str
    fallback: str | None = None
    context: Mapping[str, Any] = ()

class ResourceAttemptsError(ResourceAcquisitionError):
    default_code = "resource_attempts_failed"
    def __init__(self, attempts: tuple[AcquisitionAttempt, ...]) -> None:
        self.attempts = attempts
        super().__init__(context={"attempts": tuple({"hub": a.hub, "stage": a.stage, "code": a.code, "fallback": a.fallback, "context": a.context} for a in attempts)})
