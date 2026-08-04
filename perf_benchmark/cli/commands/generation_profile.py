"""Offline command implementation for deriving reusable generation profiles."""

from __future__ import annotations

from pathlib import Path

from perf_benchmark.application import prepare_dataset
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.tokenization import resolve_dataset_tokenizer
from perf_benchmark.datasets.tokenization.counter import TransformersTokenCounter
from perf_benchmark.datasets.tokenization.repository import verified_fingerprint
from perf_benchmark.generation.profile import build_generation_profile


def create_generation_profile(
    config,
    output: str | Path,
    *,
    tokenizer_path: str | Path | None = None,
    trust_remote_code: bool = False,
    max_samples: int = 100_000,
    max_shapes: int = 10_000,
) -> Path:
    dataset = resolve_dataset_tokenizer(config.dataset, config.target.model)
    counter = _profile_counter(
        dataset,
        tokenizer_path=tokenizer_path,
        trust_remote_code=trust_remote_code,
    )
    pipeline, prepare_config, prepared = prepare_dataset(
        dataset,
        config.workload,
        cache_policy="run-scoped",
    )
    scope = PreparedDatasetScope(pipeline, prepared, prepare_config)
    try:
        return build_generation_profile(
            prepared.store_uri,
            output,
            source=prepared.manifest.source_uri,
            source_hash=prepared.manifest.source_hash,
            tokenizer_counter=counter,
            max_samples=max_samples,
            max_shapes=max_shapes,
        )
    finally:
        scope.release()


def _profile_counter(
    dataset,
    *,
    tokenizer_path: str | Path | None,
    trust_remote_code: bool,
):
    if tokenizer_path is not None:
        path = Path(tokenizer_path).expanduser().resolve()
        fingerprint = verified_fingerprint(path, None)
        return TransformersTokenCounter(
            str(path),
            trust_remote_code=trust_remote_code,
            fingerprint=fingerprint,
        )
    tokenizer = dataset.tokenizer
    if tokenizer is None:
        return None
    path = getattr(tokenizer, "path", None)
    if path is None:
        raise ValueError("auto tokenizer must be resolved before generation profiling")
    return TransformersTokenCounter(
        str(path),
        trust_remote_code=tokenizer.trust_remote_code,
        fingerprint=tokenizer.fingerprint,
    )
