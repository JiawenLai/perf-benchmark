# Stable, immutable, and bounded error facts for cross-layer seams.

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from operator import attrgetter
from types import MappingProxyType
from typing import Any

_TRUNCATION = "..."


def _safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                str(key): _safe(item)
                for key, item in value.items()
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
    default_code, default_stage = "benchmark_error", "unknown"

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

    code = property(attrgetter("facts.code"))
    stage = property(attrgetter("facts.stage"))
    retryable = property(attrgetter("facts.retryable"))
    fallback = property(attrgetter("facts.fallback"))
    context = property(attrgetter("facts.context"))


class ConfigurationError(BenchmarkError):
    default_code, default_stage = "configuration_error", "configuration"


class ResourceAcquisitionError(BenchmarkError, ValueError):
    default_code, default_stage = "resource_acquisition_error", "acquisition"


class ResourceRevisionError(ResourceAcquisitionError):
    default_code = "resource_revision_error"


class ResourceCacheIntegrityError(ResourceAcquisitionError):
    default_code = "resource_cache_integrity_error"


class ResourcePublicationError(ResourceAcquisitionError):
    default_code = "resource_publication_error"


class DatasetPreparationError(BenchmarkError):
    default_code, default_stage = "dataset_preparation_error", "dataset_preparation"


class ProfilePreparationError(DatasetPreparationError, ValueError):
    default_code, default_stage = "profile_preparation_failed", "profile_preparation"

    def __init__(
        self,
        profile_identity: str,
        error: BaseException,
        *,
        code: str,
        stage: str,
    ) -> None:
        from perf_benchmark.core.diagnostics import persisted_error, redacted_error

        summary = redacted_error(error)
        detail = persisted_error(error)
        super().__init__(
            f"Profile preparation failed for {profile_identity}; {detail}",
            code=code,
            stage=stage,
            context={
                "profile_identity": profile_identity,
                "summary": summary,
            },
        )


class DatasetStorageLimitError(DatasetPreparationError):
    default_code = "dataset_storage_limit_error"


class DatasetSourceChangedError(DatasetPreparationError, ValueError):
    default_code = "dataset_source_changed"


class SupplyCalibrationError(BenchmarkError, RuntimeError):
    default_code = "supply_calibration_failed"
    trial_status = "invalid_supply_calibration"


class InputStarvationError(BenchmarkError, RuntimeError):
    default_code = "input_starvation"
    trial_status = "invalid_input_starvation"


class LifecycleCleanupError(BenchmarkError):
    default_code, default_stage = "lifecycle_cleanup_error", "cleanup"


class RunProvenanceError(BenchmarkError, ValueError):
    default_code, default_stage = "run_provenance_error", "provenance"


class ProtocolError(BenchmarkError):
    default_code, default_stage = "protocol_error", "protocol"


class SSEFramingError(ProtocolError):
    default_code, default_stage = "sse_framing_error", "sse_framing"


class PersistenceError(BenchmarkError):
    default_code, default_stage = "persistence_error", "persistence"


@dataclass(frozen=True, slots=True)
class AcquisitionAttempt:
    hub: str
    stage: str
    code: str
    fallback: str | None = None
    context: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "context", _safe(self.context))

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
        guidance = (
            f"download the {resource_kind} and configure an explicit local "
            f"{resource_kind} path"
        )
        super().__init__(
            f"{resource_kind} download failed: {details}; {guidance}",
            context={
                "attempts": tuple(
                    MappingProxyType(
                        {
                            "hub": item.hub,
                            "stage": item.stage,
                            "code": item.code,
                            "fallback": item.fallback,
                            "context": item.context,
                        }
                    )
                    for item in attempts
                )
            },
        )
