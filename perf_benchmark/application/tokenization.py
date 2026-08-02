from __future__ import annotations

import hashlib
import itertools
import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

from perf_benchmark.config.models import AutoTokenizerConfig, DatasetConfig, LocalTokenizerConfig
from perf_benchmark.core.resource_identity import (
    ResolvedHubRevision,
    hub_license,
    modelscope_revision_evidence,
    redacted_identity,
    revision_evidence,
)
from perf_benchmark.datasets.tokenization.repository import match_model, verified_fingerprint

_ERROR_ON_UNMATCHED, _VERIFIED_CONFIDENCE, _RESOURCE_MANIFEST = (
    "error",
    "verified",
    ".resource-manifest.json",
)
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


def _download_modelscope(
    repo_id: str, revision: str, destination: Path, trust_remote_code: bool
) -> tuple[Path, str]:
    try:
        from modelscope import snapshot_download
    except ImportError as error:
        raise RuntimeError("modelscope package is not installed") from error
    return (
        Path(
            snapshot_download(
                repo_id,
                revision=revision,
                cache_dir=str(destination),
                allow_file_pattern=list(
                    _REMOTE_FILES + (("*.py",) if trust_remote_code else ())
                ),
            )
        ),
        revision,
    )


def _download_huggingface(
    repo_id: str, revision: str, destination: Path, trust_remote_code: bool
) -> tuple[Path, str]:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as error:
        raise RuntimeError("huggingface_hub package is not installed") from error
    return Path(
        snapshot_download(
            repo_id=repo_id,
            revision=revision,
            cache_dir=str(destination),
            allow_patterns=list(_REMOTE_FILES + (("*.py",) if trust_remote_code else ())),
        )
    ), revision


def _resolve_huggingface_revision(
    repo_id: str, requested_revision: str
) -> ResolvedHubRevision:
    try:
        from huggingface_hub import HfApi
    except ImportError as error:
        raise RuntimeError("huggingface_hub package is not installed") from error
    metadata = HfApi().model_info(repo_id=repo_id, revision=requested_revision)
    return revision_evidence(
        requested_revision,
        getattr(metadata, "sha", None),
        hub_license(metadata),
    )


def _resolve_modelscope_revision(repo_id: str, requested_revision: str) -> ResolvedHubRevision:
    try:
        from modelscope.hub.api import HubApi
    except ImportError as error:
        raise RuntimeError("modelscope package is not installed") from error
    metadata = HubApi().get_model(repo_id, revision=requested_revision)
    return modelscope_revision_evidence(requested_revision, metadata)


_DOWNLOADERS = {
    "modelscope": _download_modelscope,
    "huggingface": _download_huggingface,
}
_REVISION_RESOLVERS = {
    "modelscope": _resolve_modelscope_revision,
    "huggingface": _resolve_huggingface_revision,
}


def _confined(cache_root: Path, path: Path, *, kind: str) -> Path:
    if not path.resolve().is_relative_to(cache_root.resolve()):
        raise ValueError(f"tokenizer {kind} is outside Runtime Artifact Cache")
    return path


def _verify_selected_files(
    attempt: Path, source: Path, patterns: list[str], *, publishable: bool
) -> None:
    if source.is_symlink() or not _confined(
        attempt, source, kind="downloaded resource"
    ).is_dir() or any(
        publishable and file.is_symlink()
        or not _confined(attempt, file, kind="downloaded file").is_dir()
        and publishable
        and file.name != _RESOURCE_MANIFEST
        and not any(
            file.relative_to(source).match(pattern) for pattern in patterns
        )
        for file in source.rglob("*")
    ):
        raise ValueError("download returned a file outside the selected file policy")


def _stage(stage: str, operation):
    try:
        return operation()
    except (OSError, ValueError) as error:
        raise ValueError(
            f"tokenizer acquisition failed: stage={stage} error={type(error).__name__}"
        ) from None


def _attempt_directory(cache_root: Path, path: Path) -> Path:
    if path.is_symlink() or not _confined(
        cache_root, path, kind="download temporary directory"
    ).is_dir():
        raise ValueError(
            {
                True: "tokenizer download temporary directory is outside Runtime Artifact Cache",
                False: "tokenizer download temporary directory is not a directory",
            }[path.is_symlink()]
        )
    return path


def _cleanup_attempt(cache_root: Path, temporary: Path) -> None:
    try:
        if temporary.is_symlink():
            _confined(cache_root, temporary.parent, kind="download temporary parent")
            temporary.unlink(missing_ok=True)
        else:
            shutil.rmtree(_attempt_directory(cache_root, temporary))
    except (OSError, ValueError):
        return


def _cached_generation(
    cache_root: Path,
    namespace: Path,
    identity: dict[str, object],
) -> tuple[tuple[Path, str, str] | None, tuple[str, ...]]:
    selected, failures = None, set()
    with os.scandir(namespace) as entries:
        for entry in entries:
            if not entry.is_dir(follow_symlinks=False) or not (
                manifest_path := (
                    candidate := _confined(
                        cache_root, Path(entry.path), kind="cached generation"
                    )
                )
                / _RESOURCE_MANIFEST
            ).is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(manifest, dict) or not all(
                    manifest.get(key) == value for key, value in identity.items()
                ) or _verify_selected_files(
                    candidate, candidate, identity["allow_patterns"], publishable=True
                ):
                    raise ValueError("resource manifest identity mismatch")
                if selected is None or candidate.name < selected[0].name:
                    selected = (
                        candidate,
                        str(manifest["resolved_revision"]),
                        verified_fingerprint(candidate, str(manifest["sha256"])),
                    )
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                failures.add(type(error).__name__)
    return selected, tuple(sorted(failures))


def _cache_remote_tokenizer(
    config, model_id: str, repository_root: Path | None
) -> tuple[Path, str, str]:
    cache_root = _stage(
        "cache-resolve",
        lambda: config.cache_dir.expanduser().resolve()
        if config.cache_dir is not None
        else Path(value).expanduser().resolve() / "tokenizer"
        if (value := os.getenv("PERF_RESOURCE_CACHE"))
        else (
            repository_root
            or Path(__file__).resolve().parents[2] / "repository" / "tokenizer"
        )
        / "runtime-cache",
    )
    _stage("cache-create", lambda: cache_root.mkdir(parents=True, exist_ok=True))
    failures: list[str] = []

    def failure(hub: str, stage: str, error: Exception | str) -> str:
        error_type = error if isinstance(error, str) else type(error).__name__
        return (
            f"hub={hub} repo_identity={redacted_identity(model_id)} "
            f"requested_revision_identity={redacted_identity(config.revision)} "
            f"stage={stage} error={error_type}"
        )

    for hub in config.hub_priority:
        try:
            evidence = _REVISION_RESOLVERS[hub](model_id, config.revision)
            if evidence.requested_revision != config.revision:
                raise ValueError("Hub resolver changed the requested revision")
        except Exception as error:
            failures.append(failure(hub, "resolve", error))
            continue
        identity = {
            "schema_version": 2,
            "acquisition_policy_version": "tokenizer-runtime-v1",
            "hub": hub,
            "hub_priority": list(config.hub_priority),
            "repo_id": model_id,
            "requested_revision": config.revision,
            "resolved_revision": evidence.resolved_revision,
            "license": evidence.license,
            "trust_remote_code": bool(config.trust_remote_code),
            "allow_patterns": list(
                _REMOTE_FILES + (("*.py",) if config.trust_remote_code else ())
            ),
        }
        namespace = _stage(
            "cache-namespace",
            lambda: _confined(
                cache_root,
                cache_root
                / hub
                / hashlib.sha256(
                    json.dumps(identity, sort_keys=True, separators=(",", ":")).encode(
                        "utf-8"
                    )
                ).hexdigest(),
                kind="cache namespace",
            ),
        )
        cached, cache_failures = _stage(
            "cache-verify",
            lambda: _cached_generation(cache_root, namespace, identity)
            if namespace.is_dir()
            else (None, ()),
        )
        if cached is not None:
            return cached
        failures.extend(
            failure(hub, "cache-verify", error_type)
            for error_type in cache_failures
        )
        temporary = _stage(
            "attempt-create",
            lambda: _attempt_directory(
                cache_root,
                Path(tempfile.mkdtemp(prefix="tokenizer-", dir=cache_root)),
            ),
        )
        try:
            try:
                stage = "download"
                source, downloaded_revision = _DOWNLOADERS[hub](
                    model_id,
                    evidence.resolved_revision,
                    temporary,
                    config.trust_remote_code,
                )
                stage = "verify"
                if downloaded_revision != evidence.resolved_revision:
                    raise ValueError("downloaded revision does not match resolved revision")
                _attempt_directory(cache_root, temporary)
                _verify_selected_files(
                    temporary, source, identity["allow_patterns"], publishable=False
                )
                if source.resolve() != temporary.resolve():
                    shutil.copytree(source, temporary / "files", dirs_exist_ok=True)
                    source = temporary / "files"
                _verify_selected_files(
                    temporary, source, identity["allow_patterns"], publishable=True
                )
                fingerprint = verified_fingerprint(source, None)
                stage = "manifest"
                (source / _RESOURCE_MANIFEST).write_text(
                    json.dumps(
                        identity
                        | {
                            "sha256": fingerprint,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    encoding="utf-8",
                )
                stage = "publish"
                namespace.mkdir(parents=True, exist_ok=True)
                destination = next(
                    candidate
                    for suffix in itertools.count()
                    if not (
                        candidate := _confined(
                            cache_root,
                            namespace
                            / (
                                fingerprint
                                if not suffix
                                else f"{fingerprint}-{suffix}"
                            ),
                            kind="generation destination",
                        )
                    ).exists()
                )
                os.replace(source, destination)
                return destination, evidence.resolved_revision, fingerprint
            except Exception as error:
                failures.append(
                    failure(hub, stage, error)
                )
        finally:
            _cleanup_attempt(cache_root, temporary)
    raise ValueError("tokenizer download failed: " + "; ".join(failures))


def resolve_dataset_tokenizer(
    dataset: DatasetConfig,
    model_id: str,
    *,
    repository_root: Path | None = None,
) -> DatasetConfig:
    if (config := dataset.tokenizer) is None:
        return dataset
    if isinstance(config, LocalTokenizerConfig):
        return dataset.model_copy(
            update={
                "tokenizer": config.model_copy(
                    update={
                        "path": (path := config.path.expanduser().resolve()),
                        "fingerprint": verified_fingerprint(
                            path, config.fingerprint or None
                        ),
                    }
                )
            }
        )
    assert isinstance(config, AutoTokenizerConfig)
    if (match := match_model(model_id, repository_root)) is None:
        if config.revision is not None:
            path, resolved_revision, fingerprint = _cache_remote_tokenizer(
                config, model_id, repository_root
            )
            return dataset.model_copy(
                update={
                    "tokenizer": LocalTokenizerConfig(
                        path=path,
                        trust_remote_code=config.trust_remote_code,
                        fingerprint=fingerprint,
                        source_model=model_id,
                        source_revision=resolved_revision,
                        match_confidence="verified",
                    )
                }
            )
        message = f"no bundled tokenizer matches model ID {model_id!r}"
        if config.on_unmatched == _ERROR_ON_UNMATCHED:
            raise ValueError(message)
        logging.getLogger(__name__).warning("%s; token counting disabled", message)
        return dataset.model_copy(update={"tokenizer": None})
    if match.confidence != _VERIFIED_CONFIDENCE:
        message = (
            f"tokenizer match for model ID {model_id!r} is unverified: "
            f"{match.tokenizer_id}; {match.reason or 'no compatibility evidence'}"
        )
        if config.on_unmatched == _ERROR_ON_UNMATCHED:
            raise ValueError(message)
        logging.getLogger(__name__).warning(message)
    verified_fingerprint(match.path, match.fingerprint)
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
