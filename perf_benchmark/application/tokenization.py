from __future__ import annotations

import logging
from pathlib import Path

from perf_benchmark.config.models import AutoTokenizerConfig, DatasetConfig, LocalTokenizerConfig
from perf_benchmark.datasets.tokenization.repository import match_model, verified_fingerprint
from perf_benchmark.resources.tokenizers import acquire_tokenizer_artifact

_ERROR_ON_UNMATCHED = "error"
_VERIFIED_CONFIDENCE = "verified"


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
            receipt = acquire_tokenizer_artifact(config, model_id, repository_root)
            return dataset.model_copy(
                update={
                    "tokenizer": LocalTokenizerConfig(
                        path=receipt.path,
                        trust_remote_code=config.trust_remote_code,
                        fingerprint=receipt.content_fingerprint,
                        source_model=receipt.resource_id,
                        source_revision=receipt.resolved_revision,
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
