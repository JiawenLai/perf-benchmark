from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass


_IMMUTABLE_REVISION = re.compile(r"^[0-9a-fA-F]{16,128}$")


@dataclass(frozen=True, slots=True)
class ResolvedHubRevision:
    requested_revision: str
    resolved_revision: str
    license: str | None = None

    def __post_init__(self) -> None:
        if not self.requested_revision or not self.resolved_revision:
            raise ValueError("Hub revision evidence must be non-empty")


def revision_evidence(
    requested_revision: str,
    resolved_revision: object,
    license_value: object = None,
) -> ResolvedHubRevision:
    resolved = str(resolved_revision or "")
    if resolved == requested_revision and not _IMMUTABLE_REVISION.fullmatch(resolved):
        raise ValueError("Hub metadata did not establish an immutable resolved revision")
    license_text = str(license_value).strip() if license_value is not None else None
    return ResolvedHubRevision(requested_revision, resolved, license_text or None)


def modelscope_revision_evidence(
    requested_revision: str, metadata: object
) -> ResolvedHubRevision:
    keys = ("commit_id", "commitId", "CommitId", "sha", "Sha", "SHA")
    if isinstance(metadata, dict):
        resolved = next((metadata[key] for key in keys if metadata.get(key)), None)
    else:
        resolved = next(
            (getattr(metadata, key) for key in keys if getattr(metadata, key, None)), None
        )
    return revision_evidence(requested_revision, resolved, hub_license(metadata))


def hub_license(metadata: object) -> str | None:
    containers = (
        metadata,
        _metadata_value(metadata, "card_data"),
        _metadata_value(metadata, "cardData"),
    )
    for container in containers:
        for key in ("license", "License", "license_name", "licenseName"):
            if value := _metadata_value(container, key):
                return str(value).strip() or None
    return None


def _metadata_value(metadata: object, key: str) -> object:
    if isinstance(metadata, dict):
        return metadata.get(key)
    return getattr(metadata, key, None)


def redacted_identity(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
