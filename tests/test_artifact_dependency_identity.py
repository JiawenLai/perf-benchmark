from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
from perf_benchmark.application.preparation.selection_assembly import configured_selection_assembly
from perf_benchmark.config import DatasetConfig
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.application.preparation.workload_feed import ParquetWorkloadFeed
from perf_benchmark.datasets.preparation.prepared_workload import PreparedWorkloadArtifact
from perf_benchmark.datasets.preparation import prepared_workload as prepared_workload_module
from perf_benchmark.datasets.preparation.media import MediaLimits
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig


def _selection(tmp_path: Path, write_jsonl):
    source = write_jsonl(
        "identity.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
    )
    workload = FixedConcurrencyConfig(concurrency=1)
    binding = resolve_dataset_profile_binding(dataset)
    scope = PreparedDatasetScope.acquire(
        dataset,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
    )
    prepared = scope.prepared
    selection_service = configured_selection_assembly(
        tmp_path / "selections", SelectionConfigModel(), media_limits=MediaLimits()
    )
    selection = selection_service.materialize(
        prepared, selection_service.select(prepared, run_id="identity-run")
    )
    return scope, selection


def test_feed_rejects_a_forged_prepared_workload_identity(tmp_path, write_jsonl) -> None:
    scope, selection = _selection(tmp_path, write_jsonl)
    try:
        forged = replace(selection.prepared_workload, artifact_identity="wrong")
        with pytest.raises(ValueError, match="Prepared Workload artifact identity"):
            ParquetWorkloadFeed(forged, FeedPlan(max_units=1, max_bytes=4096))
    finally:
        scope.release()


@pytest.mark.asyncio
async def test_feed_does_not_reopen_prepared_workload_after_identity_is_frozen(
    tmp_path, write_jsonl
) -> None:
    scope, selection = _selection(tmp_path, write_jsonl)
    try:
        assert not list((tmp_path / "selections").glob("selection-*"))
        assert not list((tmp_path / "selections").glob(".selection-*"))
        feed = ParquetWorkloadFeed(
            selection.prepared_workload, FeedPlan(max_units=1, max_bytes=4096)
        )
        try:
            assert [item.unit_id for item in await feed.fetch_units_async()] == ["one"]
        finally:
            await feed.close()
    finally:
        scope.release()


def test_feed_rejects_rank_ranges_outside_the_prepared_workload(
    tmp_path, write_jsonl
) -> None:
    scope, selection = _selection(tmp_path, write_jsonl)
    try:
        with pytest.raises(ValueError, match="Feed Plan rank range"):
            ParquetWorkloadFeed(
                selection.prepared_workload,
                FeedPlan(rank_start=1, rank_count=1, max_units=1, max_bytes=4096),
            )
    finally:
        scope.release()


def test_prepared_workload_rejects_corrupt_turn_ipc(tmp_path, write_jsonl) -> None:
    scope, selection = _selection(tmp_path, write_jsonl)
    try:
        turns = (
            Path(selection.prepared_workload.store_uri)
            / PreparedWorkloadArtifact.TURNS_NAME
        )
        turns.write_bytes(b"not-arrow-ipc")
        with pytest.raises(ValueError, match="artifact identity"):
            PreparedWorkloadArtifact.validate(selection.prepared_workload.store_uri)
    finally:
        scope.release()


def test_feed_constructor_does_not_repeat_full_artifact_validation(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    scope, selection = _selection(tmp_path, write_jsonl)
    try:
        monkeypatch.setattr(
            PreparedWorkloadArtifact,
            "validate",
            classmethod(lambda _cls, _target: (_ for _ in ()).throw(
                AssertionError("runtime repeated full artifact validation")
            )),
        )
        feed = ParquetWorkloadFeed(
            selection.prepared_workload, FeedPlan(max_units=1, max_bytes=4096)
        )
        asyncio.run(feed.close())
    finally:
        scope.release()


def test_prepared_workload_publish_failure_removes_target_and_staging(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "publish-failure.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared-publish-failure",
    )
    workload = FixedConcurrencyConfig(concurrency=1)
    binding = resolve_dataset_profile_binding(dataset)
    scope = PreparedDatasetScope.acquire(
        dataset,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
    )
    selection_dir = tmp_path / "selection-publish-failure"
    service = configured_selection_assembly(
        selection_dir,
        SelectionConfigModel(),
        required_units=1,
        media_limits=MediaLimits(),
    )
    pool = service.select(scope.prepared, run_id="publish-failure")

    def fail_publish(_source, _target) -> None:
        raise OSError("atomic publish failed")

    monkeypatch.setattr(prepared_workload_module.os, "replace", fail_publish)
    try:
        with pytest.raises(OSError, match="atomic publish failed"):
            service.materialize(scope.prepared, pool)
    finally:
        scope.release()

    assert not list(selection_dir.glob("prepared-workload-*"))
    assert not list(selection_dir.glob(".prepared-workload-*"))
    assert not list(selection_dir.glob(".prepared-media-*"))
