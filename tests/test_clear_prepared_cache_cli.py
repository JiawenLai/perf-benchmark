from __future__ import annotations

from pathlib import Path

from perf_benchmark.cli import main
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    CompletionInput,
    PreparationJournal,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.cache import PreparedDatasetCache
from perf_benchmark.datasets.preparation.construction import (
    WorkloadConstruction,
)


def test_clear_prepared_cache_removes_reusable_artifacts_under_work_dir(
    tmp_path: Path, capsys
) -> None:
    work_dir = tmp_path / "work"
    prepared = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=(
            CanonicalWorkloadRecord(
                source_request_id="one",
                request_projection_id="one",
                model_input=CompletionInput("hello"),
                input_kind=CanonicalInputKind.COMPLETION,
                source_order=0,
            ),
        ),
        journal=PreparationJournal(counts={"source_rows": 1}),
        construction=WorkloadConstruction(WorkloadView.REQUEST),
    )
    cache = PreparedDatasetCache(work_dir / "cache")
    key = cache.store({}, "source", 1, None, prepared)
    assert main(["clear-prepared-cache", "--work-dir", str(work_dir)]) == 0

    assert not (cache.root / key).exists()
    assert '"removed": 1' in capsys.readouterr().out
