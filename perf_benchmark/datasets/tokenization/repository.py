from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from perf_benchmark.datasets.io.path_index import iter_disk_sorted_files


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
    if override:
        return Path(override).expanduser().resolve()
    candidates = (
        Path(__file__).resolve().parents[3] / "repository" / "tokenizer",
        _installed_tokenizer_repository(),
        Path(sys.prefix).resolve() / "repository" / "tokenizer",
        Path(__file__).resolve().parents[2] / "repository" / "tokenizer",
    )
    return next(
        (path for path in candidates if path is not None and (path / "index.json").is_file()),
        candidates[0],
    )


def _installed_tokenizer_repository() -> Path | None:
    try:
        package = distribution("perf-benchmark")
    except PackageNotFoundError:
        return None
    return next(
        (
            package.locate_file(item).resolve().parent
            for item in package.files or ()
            if str(item).replace("\\", "/").endswith("repository/tokenizer/index.json")
        ),
        None,
    )


def normalize_model_id(model_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", model_id.lower()).strip("-")


def directory_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    for file in iter_disk_sorted_files(path, recursive=True):
        if (
            "__pycache__" in file.parts
            or file.suffix in {".pyc", ".pyo"}
            or file.name == ".resource-manifest.json"
        ):
            continue
        file_digest = hashlib.sha256()
        with file.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                file_digest.update(chunk)
            digest.update(
                file.relative_to(path).as_posix().encode()
                + b"\0"
                + file_digest.digest()
            )
    return digest.hexdigest()


def match_model(model_id: str, root: Path | None = None) -> TokenizerMatch | None:
    root = root or tokenizer_repository_root()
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


def verified_fingerprint(path: Path, expected: str | None) -> str:
    if not path.is_dir():
        raise ValueError(f"tokenizer directory does not exist: {path}")
    actual = directory_fingerprint(path)
    if expected is not None and actual != expected:
        raise ValueError(
            f"tokenizer fingerprint mismatch for {path}: expected {expected}, got {actual}"
        )
    return actual
