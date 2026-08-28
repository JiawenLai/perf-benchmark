from __future__ import annotations

from support import configured_effective_config

import asyncio
import json
import shutil
import threading
from dataclasses import replace

import pytest
from pydantic import ValidationError

from perf_benchmark.application.preparation.workload_preparer import (
    ExecutionPlan,
    PreparationIntent,
    WorkloadPreparer,
)
from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    EffectiveConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.application.preparation.workload_feed import ParquetWorkloadFeed
from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.datasets.preparation.configuration import (
    DatasetPreparationConfig,
    derive_preparation_intent,
)
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCatalog,
    built_in_profile_definitions,
)
from perf_benchmark.datasets.preparation.routes import (
    PreparationBinding,
    PreparationRouteKind,
    resolve_preparation_route,
)
from perf_benchmark.application.preparation.selection_assembly import SelectionAssemblyService


def _config(tmp_path) -> EffectiveConfig:
    source = tmp_path / "source.jsonl"
    source.write_text(
        json.dumps(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "token_name": "user-1",
                "created": "2026-08-09T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return configured_effective_config(
        target=TargetConfig(
            base_url="http://localhost",
            model="model",
            extra_body={"nested": {"values": ["one"]}},
        ),
        dataset=DatasetConfig(
            path=source,
            profile="external-profile",
            work_dir=tmp_path / "work",
            cache_policy="run-scoped",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )


def test_generated_route_decisions_are_immutable(tmp_path):
    config = DatasetPreparationConfig(
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        work_dir=tmp_path / "work",
        generation={
            "kind": "tokenizer-random",
            "input_kind": "chat",
            "count": 2,
            "input_tokens": {"distribution": "constant", "value": 2},
            "requested_output_tokens": {"distribution": "constant", "value": 1},
        },
    )
    route = resolve_preparation_route(
        derive_preparation_intent(config), profile_binding=None
    )

    with pytest.raises(ValidationError):
        route.generation.count = 3


def test_preparation_binding_deeply_freezes_settings():
    binding = PreparationBinding(
        "profile", "v1", "name", "1", {"values": ["one"]}
    )

    with pytest.raises(TypeError):
        binding.settings["values"] += ("two",)


def test_execution_plan_release_preserves_primary_error_and_collects_cleanup():
    calls = []

    class TrialRun:
        def release_artifacts(self):
            calls.append("trial")
            return (RuntimeError("workload cleanup"),)

    class Scope:
        cleanup_error = RuntimeError("dataset cleanup")

        def release(self, _primary_error):
            calls.append("dataset")

    plan = object.__new__(ExecutionPlan)
    object.__setattr__(plan, "trial_run", TrialRun())
    object.__setattr__(plan, "scope", Scope())
    object.__setattr__(plan, "_released", False)
    primary = RuntimeError("primary")

    assert len(plan.release(primary)) == 2
    assert calls == ["trial", "dataset"]
    assert [str(error) for error in primary.cleanup_failures] == [
        "workload cleanup",
        "dataset cleanup",
    ]
    assert plan.release(primary) == ()
@pytest.mark.asyncio
async def test_workload_preparer_freezes_one_route_and_artifact_handoff(
    tmp_path, monkeypatch
):
    base = next(
        definition
        for definition in built_in_profile_definitions()
        if definition.name == "openai-messages"
    )
    discoveries = 0
    source_reads = 0
    load = DatasetLoader.load

    def discover(_cls):
        nonlocal discoveries
        discoveries += 1
        return ProfileCatalog((replace(base, name="external-profile"),))

    def read_once(self, source):
        nonlocal source_reads
        source_reads += 1
        if source_reads > 1:
            raise AssertionError("published source data was reopened")
        return load(self, source)

    monkeypatch.setattr(ProfileCatalog, "discover", classmethod(discover))
    monkeypatch.setattr(DatasetLoader, "load", read_once)

    async def preflight_model(*_args):
        return "model"

    async def probe_server_diagnostics(_graph, _api_key):
        return {}

    plan = await WorkloadPreparer(
        preflight_model=preflight_model,
        probe_server_diagnostics=probe_server_diagnostics,
    ).prepare(PreparationIntent(_config(tmp_path)))

    assert discoveries == 1
    assert source_reads == 1
    assert plan.route.kind is PreparationRouteKind.SOURCE
    assert plan.route.input_kind is CanonicalInputKind.CHAT
    assert plan.prepared_dataset_identity == plan.prepared.snapshot_id
    assert plan.prepared_workload_identities == tuple(
        item.prepared_workload.artifact_identity
        for item in plan.trial_run.snapshot.selections
    )
    assert [binding.as_dict() for binding in plan.preparation_bindings] == [
        {
            "slot": "profile",
            "contract_version": "dataset-profile-v1",
            "name": "external-profile",
            "version": base.version,
            "settings": {},
        }
    ]
    assert not hasattr(plan.preparation_bindings[0], "instantiate")
    feed = ParquetWorkloadFeed(
        plan.trial_run.snapshot.selections[0].prepared_workload,
        FeedPlan(rank_count=1),
    )
    try:
        assert len(await feed.fetch_units_async()) == 1
    finally:
        await feed.close()
    assert source_reads == 1
    with pytest.raises(AttributeError):
        plan.config.target.model = "mutated"
    with pytest.raises(TypeError):
        plan.config.target.extra_body["nested"]["values"] += ("two",)
    with pytest.raises(AttributeError):
        _ = plan.config._model
    with pytest.raises(TypeError):
        plan.diagnostics_probe["plugins"] = {}
    assert plan.release() == ()
    assert plan.release() == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [False, True])
async def test_workload_preparer_releases_run_scoped_dataset_on_failure_or_cancellation(
    tmp_path, monkeypatch, cancelled
):
    base = next(
        definition
        for definition in built_in_profile_definitions()
        if definition.name == "openai-messages"
    )
    monkeypatch.setattr(
        ProfileCatalog,
        "discover",
        classmethod(
            lambda _cls: ProfileCatalog((replace(base, name="external-profile"),))
        ),
    )

    async def preflight_model(*_args):
        if cancelled:
            raise asyncio.CancelledError
        raise RuntimeError("preflight failed")

    async def probe_server_diagnostics(_graph, _api_key):
        return {}

    preparer = WorkloadPreparer(
        preflight_model=preflight_model,
        probe_server_diagnostics=probe_server_diagnostics,
    )
    expected = asyncio.CancelledError if cancelled else RuntimeError
    config = _config(tmp_path)
    config = config.model_copy(
        update={"target": config.target.model_copy(update={"model": ""})}
    )
    with pytest.raises(expected):
        await preparer.prepare(PreparationIntent(config))

    assert preparer.scope is None
    assert list((tmp_path / "work").glob("prepared-*")) == []
    assert list((tmp_path / "selections").glob("selection-*")) == []
    assert list((tmp_path / "selections").glob("prepared-workload-*")) == []


@pytest.mark.asyncio
async def test_cancellation_during_dataset_acquisition_releases_published_scope(
    tmp_path, monkeypatch
):
    base = next(
        definition
        for definition in built_in_profile_definitions()
        if definition.name == "openai-messages"
    )
    monkeypatch.setattr(
        ProfileCatalog,
        "discover",
        classmethod(
            lambda _cls: ProfileCatalog((replace(base, name="external-profile"),))
        ),
    )
    original = PreparedDatasetScope.acquire
    published = threading.Event()
    resume = threading.Event()
    scopes = []

    def delayed_acquire(*args, **kwargs):
        scope = original(*args, **kwargs)
        scopes.append(scope)
        published.set()
        resume.wait()
        return scope

    monkeypatch.setattr(
        "perf_benchmark.application.preparation.workload_preparer.PreparedDatasetScope.acquire",
        delayed_acquire,
    )

    async def unused(*_args):
        raise AssertionError("preflight must not start")

    task = asyncio.create_task(
        WorkloadPreparer(
            preflight_model=unused,
            probe_server_diagnostics=unused,
        ).prepare(PreparationIntent(_config(tmp_path)))
    )
    await asyncio.to_thread(published.wait)
    task.cancel()
    resume.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert scopes[0].released is True
    assert list((tmp_path / "work").glob("prepared-*")) == []


@pytest.mark.asyncio
async def test_trial_preparation_failure_releases_published_selection(
    tmp_path, monkeypatch
):
    base = next(
        definition
        for definition in built_in_profile_definitions()
        if definition.name == "openai-messages"
    )
    monkeypatch.setattr(
        ProfileCatalog,
        "discover",
        classmethod(
            lambda _cls: ProfileCatalog((replace(base, name="external-profile"),))
        ),
    )
    monkeypatch.setattr(
        SelectionAssemblyService,
        "_materialize_selected_workload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("workload materialization failed")
        ),
    )

    async def unused(*_args):
        raise AssertionError("preflight must not start")

    with pytest.raises(RuntimeError, match="workload materialization failed"):
        await WorkloadPreparer(
            preflight_model=unused,
            probe_server_diagnostics=unused,
        ).prepare(PreparationIntent(_config(tmp_path)))

    assert list((tmp_path / "selections").glob("selection-*")) == []
    assert list((tmp_path / "selections").glob("prepared-workload-*")) == []


@pytest.mark.asyncio
async def test_cancellation_during_trial_preparation_releases_published_artifacts(
    tmp_path, monkeypatch
):
    base = next(
        definition
        for definition in built_in_profile_definitions()
        if definition.name == "openai-messages"
    )
    monkeypatch.setattr(
        ProfileCatalog,
        "discover",
        classmethod(
            lambda _cls: ProfileCatalog((replace(base, name="external-profile"),))
        ),
    )
    published = threading.Event()
    resume = threading.Event()

    class PublishedTrialRun:
        def release_artifacts(self):
            shutil.rmtree(tmp_path / "selections" / "selection-published")
            shutil.rmtree(tmp_path / "selections" / "prepared-workload-published")
            return ()

    def delayed_prepare_trial_run(*_args, **_kwargs):
        (tmp_path / "selections" / "selection-published").mkdir(parents=True)
        (tmp_path / "selections" / "prepared-workload-published").mkdir()
        published.set()
        resume.wait()
        return PublishedTrialRun()

    monkeypatch.setattr(
        "perf_benchmark.application.preparation.workload_preparer.prepare_trial_run",
        delayed_prepare_trial_run,
    )

    async def unused(*_args):
        raise AssertionError("preflight must not start")

    task = asyncio.create_task(
        WorkloadPreparer(
            preflight_model=unused,
            probe_server_diagnostics=unused,
        ).prepare(PreparationIntent(_config(tmp_path)))
    )
    await asyncio.to_thread(published.wait)
    task.cancel()
    resume.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert list((tmp_path / "selections").glob("selection-*")) == []
    assert list((tmp_path / "selections").glob("prepared-workload-*")) == []
