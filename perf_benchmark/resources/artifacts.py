"""Small, deterministic seam for runtime resource acquisition."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping
from perf_benchmark.core.errors import AcquisitionAttempt, ResourceAcquisitionError, ResourceAttemptsError

@dataclass(frozen=True, slots=True)
class RuntimeArtifactRequest:
    kind: str
    resource_id: str
    requested_revision: str
    hubs: tuple[str, ...] = ("modelscope", "huggingface")
    trust_remote_code: bool = False

@dataclass(frozen=True, slots=True)
class RuntimeArtifactReceipt:
    kind: str
    resource_id: str
    hub: str
    requested_revision: str
    resolved_revision: str
    content_fingerprint: str
    path: Path

class RuntimeArtifactAcquirer:
    """Own ordered fallback; adapters only return verified immutable facts."""
    def __init__(self, adapters: Mapping[str, Callable[[RuntimeArtifactRequest, str], RuntimeArtifactReceipt]]) -> None:
        self._adapters = dict(adapters)

    def acquire(self, request: RuntimeArtifactRequest) -> RuntimeArtifactReceipt:
        attempts: list[AcquisitionAttempt] = []
        for hub in request.hubs:
            adapter = self._adapters.get(hub)
            if adapter is None:
                attempts.append(AcquisitionAttempt(hub, "resolve", "unsupported_hub", "next_hub"))
                continue
            try:
                receipt = adapter(request, hub)
                if receipt.requested_revision != request.requested_revision:
                    raise ResourceAcquisitionError("adapter changed requested revision", code="resource_revision_error", stage="resolve", fallback="next_hub")
                if receipt.resolved_revision in {"", request.requested_revision} and request.requested_revision not in {"main", "master", "latest"}:
                    raise ResourceAcquisitionError("immutable resolved revision evidence missing", code="resource_revision_error", stage="resolve", fallback="next_hub")
                if receipt.kind != request.kind or receipt.resource_id != request.resource_id:
                    raise ResourceAcquisitionError("artifact identity mismatch", code="resource_cache_integrity_error", stage="verify", fallback="next_hub")
                return receipt
            except Exception as error:
                facts = getattr(error, "facts", None)
                attempts.append(AcquisitionAttempt(hub, getattr(facts, "stage", "acquire"), getattr(facts, "code", type(error).__name__), "next_hub", getattr(facts, "context", {})))
        raise ResourceAttemptsError(tuple(attempts))
