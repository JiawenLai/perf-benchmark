from __future__ import annotations

import json

import duckdb

from perf_benchmark.scheduling.models import FixedActiveSessionsConfig, SessionRequestRateConfig
from perf_benchmark.core.models import DatasetDiagnostics, DatasetManifest, PreparedDataset
from perf_benchmark.datasets.preparation import CanonicalRecordStore
from perf_benchmark.datasets.preparation.configuration import DatasetPreparationConfig
from perf_benchmark.datasets.preparation.configuration import derive_preparation_intent
from perf_benchmark.datasets.preparation.construction import WorkloadUnitKind
from perf_benchmark.datasets.preparation.preparer import DatasetPreparer
from perf_benchmark.datasets.preparation.routes import (
    PreparationRouteKind,
    ResolvedPreparationRoute,
    route_profile_binding,
    resolve_preparation_route,
)
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding

_NO_GENERATION_MODE = ""


def resolve_dataset_profile_binding(dataset):
    if dataset.profile is None:
        return None
    return resolve_profile_binding(dataset.profile, dataset.profile_settings)


def resolve_dataset_preparation_route(dataset, workload, *, profile_binding=None):
    return resolve_preparation_route(
        derive_preparation_intent(preparation_config(dataset, workload)),
        profile_binding=profile_binding,
    )


def prepare_application_dataset(
    dataset,
    workload,
    *,
    route: ResolvedPreparationRoute,
    global_seed: int,
    cache_policy: str | None = None,
) -> PreparedDataset:
    config = preparation_config(dataset, workload)
    tokenizer = _load_tokenizer(config) if config.generation is not None else None
    reference = DatasetPreparer(dataset.work_dir).prepare(
        config,
        route=route,
        global_seed=global_seed,
        tokenizer=tokenizer,
        cache_policy=cache_policy,
    )
    journal = CanonicalRecordStore.open_journal(reference)
    candidates = reference.location / CanonicalRecordStore.CANDIDATES_NAME
    with duckdb.connect() as connection:
        unit_count = connection.execute(
            "SELECT COUNT(*) FROM read_parquet(?)", (str(candidates),)
        ).fetchone()[0]
    route_kind = route.kind.value
    loader = journal.diagnostics.get("loader", "unbound")
    profile_binding = route_profile_binding(route)
    profile = (
        "generated"
        if profile_binding is None
        else f"{profile_binding.definition.name}@{profile_binding.definition.version}"
    )
    # Selection rows need a stable operational identity. The canonical
    # preparation contract exposes only the published artifact locator, so
    # this is not a source/configuration fingerprint.
    snapshot_id = reference.artifact_identity
    manifest = DatasetManifest(
        source_uri=str(getattr(route, "source_locator", None) or route_kind),
        source_hash=reference.artifact_identity,
        reader_name=loader,
        normalizer_name=profile,
        builder_name="canonical-workload-construction@1",
        plugin_versions={loader: loader.rpartition("@")[2], profile: profile.rpartition("@")[2]},
        raw_count=journal.counts.get("loaded", 0),
        normalized_count=journal.counts.get("canonical", 0),
        unit_count=unit_count,
        rejected_count=journal.counts.get("rejected", 0),
        plugin_bindings=(
            {"category": "dataset-loader", "name": loader, "version": loader.rpartition("@")[2]},
            {"category": "dataset-profile", "name": profile, "version": profile.rpartition("@")[2]},
        ),
        source_provenance=_source_provenance(config, journal),
        diagnostics=DatasetDiagnostics(
            cache_status=journal.diagnostics.get("cache", "miss"),
            cache_key="",
            prepared_db_bytes=sum(
                path.stat().st_size for path in reference.location.iterdir() if path.is_file()
            ),
            data_plane="canonical-parquet",
            generation_mode=(
                _NO_GENERATION_MODE
                if route.kind is PreparationRouteKind.SOURCE
                else route_kind
            ),
        ),
    )
    return PreparedDataset(
        snapshot_id, str(reference.location), manifest, reference=reference
    )


def preparation_config(dataset, workload) -> DatasetPreparationConfig:
    session_workload = isinstance(
        workload, (FixedActiveSessionsConfig, SessionRequestRateConfig)
    )
    profile = dataset.profile
    return DatasetPreparationConfig(
        path=dataset.path,
        profile=profile,
        profile_settings=dataset.profile_settings,
        tokenizer=None if dataset.tokenizer is None else dataset.tokenizer.path,
        generation=(
            None
            if dataset.generation is None
            else dataset.generation.model_dump(mode="json")
        ),
        unit_kind=(
            WorkloadUnitKind.SESSION.value
            if session_workload
            else WorkloadUnitKind.INDEPENDENT.value
        ),
        conversation_partition=(
            None
            if dataset.conversation_partition is None
            else dataset.conversation_partition.model_dump(mode="json")
        ),
        work_dir=dataset.work_dir,
        memory_budget_mb=dataset.memory_budget_mb,
        ingest_batch_rows=dataset.ingest_batch_rows,
        ingest_batch_bytes=dataset.ingest_batch_bytes,
        cache_policy=(
            "reuse"
            if getattr(dataset, "cache_policy", "reuse") is None
            else getattr(dataset, "cache_policy", "reuse")
        ),
    )


def _source_provenance(config, journal) -> dict[str, object]:
    result: dict[str, object] = {
        "resource_locator": str(config.path or ""),
    }
    for name, value in sorted(journal.diagnostics.items()):
        if name.startswith("source_"):
            result[name.removeprefix("source_")] = value
    result["provider"] = journal.diagnostics.get("source_provider", "generated")
    result.pop("provider_attempts", None)
    if attempts := journal.diagnostics.get("source_provider_attempts"):
        result["provider_attempts"] = json.loads(attempts)
    return result

def _load_tokenizer(config: DatasetPreparationConfig):
    if config.tokenizer is None:
        raise ValueError(f"{config.generation.kind} requires a resolved tokenizer")
    try:
        from transformers import AutoTokenizer
    except ImportError as error:
        raise RuntimeError("transformers is required for random dataset preparation") from error
    return AutoTokenizer.from_pretrained(config.tokenizer, local_files_only=True)


__all__ = [
    "prepare_application_dataset",
    "preparation_config",
    "resolve_dataset_preparation_route",
    "resolve_dataset_profile_binding",
]
