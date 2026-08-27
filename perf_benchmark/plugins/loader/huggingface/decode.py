"""huggingface Hub load path owned by the huggingface Loader Plugin."""

from __future__ import annotations

from collections.abc import Iterator

from perf_benchmark.datasets.preparation.loaders.support import (
    DatasetLoadingPlan,
    DatasetProvenance,
    LoaderError,
    rows_to_batches,
)
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch


def load_huggingface_batches(
    locator: str,
    repository: str,
    revision: str | None,
    split: str,
    plan: DatasetLoadingPlan,
) -> tuple[DatasetProvenance, Iterator[ProfileInputBatch]]:
    """Acquire a Hugging Face Hub dataset and yield ProfileInputBatch values."""

    try:
        from datasets import load_dataset
    except ImportError as error:
        raise LoaderError(
            f"explicit HuggingFace dataset locator {locator!r} is unavailable"
        ) from error
    try:
        options: dict[str, object] = {"split": split, "streaming": True}
        if revision is not None:
            options["revision"] = revision
        rows = load_dataset(repository, **options)
    except Exception as error:
        raise LoaderError(
            f"failed to acquire explicit HuggingFace dataset locator {locator!r}"
        ) from error
    integrity = {"split": split}
    if revision is not None:
        integrity["revision"] = revision
    provenance = DatasetProvenance(
        "huggingface",
        repository,
        resolved_revision=revision,
        integrity=integrity,
    )
    return provenance, rows_to_batches(rows, provenance, plan)


__all__ = ["load_huggingface_batches"]
