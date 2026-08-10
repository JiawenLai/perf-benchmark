from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from perf_benchmark.config.models import DatasetConfig, LocalTokenizerConfig
from perf_benchmark.core.errors import ResourceAcquisitionError
from perf_benchmark.core.resource_locator import (
    HUB_PROVIDER_CHAIN,
    ResourceLocationKind,
    ResourceLocatorError,
    locate_resource,
)
from perf_benchmark.datasets.tokenization.repository import match_model
from perf_benchmark.resources.tokenizers import acquire_tokenizer_artifact
from perf_benchmark.datasets.preparation.routes import (
    ResolvedPreparationRoute,
    route_profile_binding,
)
from perf_benchmark.datasets.tokenization.counter import TransformersTokenCounter

_VERIFIED_CONFIDENCE = "verified"
_HUB_ATTEMPT_DETAIL = " after HuggingFace and ModelScope attempts"
_UNAVAILABLE_VERSION = "unavailable"


@dataclass(frozen=True, slots=True)
class TokenizerRequirement:
    required: bool
    reasons: tuple[str, ...] = ()


def derive_tokenizer_requirement(route: ResolvedPreparationRoute) -> TokenizerRequirement:
    profile_binding = route_profile_binding(route)
    profile = None if profile_binding is None else profile_binding.definition
    reasons: list[str] = []
    if getattr(route, "generation", None) is not None:
        reasons.append("token-generation")
    if profile is not None and profile.capabilities.tokenizer_required:
        reasons.append("profile-required")
    accepts_tokenizer = profile is None or (
        profile.capabilities.tokenizer_required
        or profile.capabilities.tokenizer_supported
    )
    if accepts_tokenizer and route.tokenizer is not None:
        reasons.append("explicit-tokenizer")
    return TokenizerRequirement(bool(reasons), tuple(reasons))


def resolve_dataset_tokenizer(
    dataset: DatasetConfig,
    model_id: str,
    *,
    repository_root: Path | None = None,
    required: bool = True,
) -> DatasetConfig:
    if not required:
        return dataset.model_copy(update={"tokenizer": None})
    if (config := dataset.tokenizer) is None:
        return _resolve_inferred_tokenizer(dataset, model_id, repository_root)
    path = config.path.expanduser().resolve()
    if not path.is_dir():
        raise ValueError(f"tokenizer directory does not exist: {path}")
    return dataset.model_copy(
        update={
            "tokenizer": config.model_copy(
                update={
                    "path": path,
                    "backend_version": config.backend_version
                    or _tokenizer_backend_version(),
                }
            )
        }
    )


def load_resolved_token_counter(dataset: DatasetConfig):
    config = dataset.tokenizer
    if config is None:
        return None
    return TransformersTokenCounter(
        str(config.path),
        trust_remote_code=config.trust_remote_code,
        resource_identity=_tokenizer_resource_identity(config),
        backend_version=config.backend_version or None,
    )


def _resolve_inferred_tokenizer(
    dataset: DatasetConfig,
    model_id: str,
    repository_root: Path | None,
) -> DatasetConfig:
    model_id = model_id.strip()
    if not model_id:
        raise ValueError(
            "tokenizer is required but target.model is empty; configure an explicit "
            "local tokenizer path"
        )
    inferred = _InferredTokenizerConfig()
    hub_error: ResourceAcquisitionError | None = None
    try:
        located = locate_resource(
            model_id,
            resource_kind="tokenizer",
            require_local_exists=False,
        )
    except ResourceLocatorError:
        located = None
    if located is not None and located.kind is ResourceLocationKind.HUB:
        try:
            receipt = acquire_tokenizer_artifact(inferred, model_id)
        except ResourceAcquisitionError as error:
            hub_error = error
        else:
            return dataset.model_copy(
                update={
                    "tokenizer": LocalTokenizerConfig(
                        path=receipt.path,
                        trust_remote_code=inferred.trust_remote_code,
                        source_model=receipt.resource_id,
                        source_revision=receipt.resolved_revision,
                        source_provider=receipt.hub,
                        match_confidence="verified",
                        backend_version=_tokenizer_backend_version(),
                    )
                }
            )
    match = match_model(model_id, repository_root)
    if match is not None and match.confidence == _VERIFIED_CONFIDENCE:
        if not match.path.is_dir():
            raise ValueError(f"bundled tokenizer directory does not exist: {match.path}")
        return dataset.model_copy(
            update={
                "tokenizer": LocalTokenizerConfig(
                    path=match.path,
                    trust_remote_code=match.trust_remote_code,
                    source_model=match.source_model,
                    source_provider="bundled",
                    match_confidence=match.confidence,
                    backend_version=_tokenizer_backend_version(),
                )
            }
        )
    detail = _HUB_ATTEMPT_DETAIL if hub_error else str()
    raise ValueError(
        f"no verified tokenizer matches target model {model_id!r}{detail}; "
        "configure an explicit local tokenizer path"
    ) from hub_error


def _tokenizer_backend_version() -> str:
    try:
        return version("transformers")
    except PackageNotFoundError:
        return _UNAVAILABLE_VERSION


def _tokenizer_resource_identity(config: LocalTokenizerConfig) -> str:
    if config.source_model is None:
        return f"local:{config.path}"
    revision = config.source_revision or "default"
    return f"{config.source_provider}:{config.source_model}@{revision}"


@dataclass(frozen=True, slots=True)
class _InferredTokenizerConfig:
    revision: str | None = None
    hub_priority: tuple[str, ...] = HUB_PROVIDER_CHAIN
    trust_remote_code: bool = False
