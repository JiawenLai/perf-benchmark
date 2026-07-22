from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.config.models import (
    AutoTokenizerConfig,
    DatasetConfig,
    LocalTokenizerConfig,
)


@dataclass(frozen=True, slots=True)
class TokenizerMatch:
    tokenizer_id: str
    path: Path
    source_model: str
    fingerprint: str
    trust_remote_code: bool
    confidence: str
    reason: str | None


def tokenizer_repository_root() -> Path:
    override = os.getenv("PERF_TOKENIZER_REPOSITORY")
    return (
        Path(override).expanduser().resolve()
        if override
        else Path(__file__).with_name("repository") / "tokenizer"
    )


def normalize_model_id(model_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", model_id.lower()).strip("-")


def directory_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    for file in sorted(item for item in path.rglob("*") if item.is_file()):
        digest.update(file.relative_to(path).as_posix().encode())
        digest.update(b"\0")
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def resolve_dataset_tokenizer(
    dataset: DatasetConfig,
    model_id: str,
    *,
    repository_root: Path | None = None,
) -> DatasetConfig:
    config = dataset.tokenizer
    if config is None:
        return dataset
    if isinstance(config, LocalTokenizerConfig):
        path = config.path.expanduser().resolve()
        fingerprint = _verified_fingerprint(path, config.fingerprint or None)
        return dataset.model_copy(
            update={
                "tokenizer": config.model_copy(
                    update={"path": path, "fingerprint": fingerprint}
                )
            }
        )
    assert isinstance(config, AutoTokenizerConfig)
    match = _match_model(model_id, repository_root or tokenizer_repository_root())
    if match is None:
        message = f"no bundled tokenizer matches model ID {model_id!r}"
        if config.on_unmatched == "error":
            raise ValueError(message)
        logging.getLogger(__name__).warning("%s; token counting disabled", message)
        return dataset.model_copy(update={"tokenizer": None})
    if match.confidence != "verified":
        message = (
            f"tokenizer match for model ID {model_id!r} is unverified: "
            f"{match.tokenizer_id}; {match.reason or 'no compatibility evidence'}"
        )
        if config.on_unmatched == "error":
            raise ValueError(message)
        logging.getLogger(__name__).warning(message)
    _verified_fingerprint(match.path, match.fingerprint)
    logging.getLogger(__name__).info(
        "tokenizer_resolved model=%s normalized=%s tokenizer=%s confidence=%s",
        model_id,
        normalize_model_id(model_id),
        match.tokenizer_id,
        match.confidence,
    )
    return dataset.model_copy(
        update={
            "tokenizer": LocalTokenizerConfig(
                path=match.path,
                trust_remote_code=match.trust_remote_code,
                fingerprint=match.fingerprint,
                source_model=match.source_model,
                match_confidence=match.confidence,
            )
        }
    )


def _match_model(model_id: str, root: Path) -> TokenizerMatch | None:
    index_path = root / "index.json"
    try:
        payload = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read bundled tokenizer index: {index_path}: {error}") from error
    normalized = normalize_model_id(model_id)
    for entry in payload.get("entries", ()):
        if any(re.search(pattern, normalized) for pattern in entry.get("patterns", ())):
            return TokenizerMatch(
                tokenizer_id=entry["id"],
                path=root / entry["path"],
                source_model=entry["source_model"],
                fingerprint=entry["fingerprint"],
                trust_remote_code=bool(entry.get("trust_remote_code", False)),
                confidence=entry["confidence"],
                reason=entry.get("reason"),
            )
    return None


def _verified_fingerprint(path: Path, expected: str | None) -> str:
    if not path.is_dir():
        raise ValueError(f"tokenizer directory does not exist: {path}")
    actual = directory_fingerprint(path)
    if expected is not None and actual != expected:
        raise ValueError(
            f"tokenizer fingerprint mismatch for {path}: expected {expected}, got {actual}"
        )
    return actual
