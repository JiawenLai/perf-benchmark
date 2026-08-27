"""modelscope Hub load path owned by the modelscope Loader Plugin."""

from __future__ import annotations

from collections.abc import Iterator

from perf_benchmark.datasets.preparation.loaders.support import (
    DatasetLoadingPlan,
    DatasetProvenance,
    LoaderError,
    rows_to_batches,
)
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch


def load_modelscope_batches(
    locator: str,
    repository: str,
    revision: str | None,
    split: str,
    plan: DatasetLoadingPlan,
) -> tuple[DatasetProvenance, Iterator[ProfileInputBatch]]:
    """Acquire a ModelScope Hub dataset and yield ProfileInputBatch values."""

    try:
        from modelscope.msdatasets import MsDataset
    except ImportError as error:
        raise LoaderError(
            f"dataset locator {locator!r} is unavailable through ModelScope"
        ) from error
    try:
        options: dict[str, object] = {"split": split, "use_streaming": True}
        if revision is not None:
            options["revision"] = revision
        rows = MsDataset.load(repository, **options)
    except Exception as error:
        raise LoaderError(f"failed to acquire dataset locator {locator!r}") from error
    integrity = {"split": split}
    if revision is not None:
        integrity["revision"] = revision
    provenance = DatasetProvenance(
        "modelscope",
        repository,
        resolved_revision=revision,
        integrity=integrity,
    )
    return provenance, rows_to_batches(rows, provenance, plan)


__all__ = ["load_modelscope_batches"]
