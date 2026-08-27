from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from perf_benchmark.scheduling.models import FixedActiveSessionsConfig, SessionRequestRateConfig
from perf_benchmark.core.models import DatasetDiagnostics, PreparedDatasetFacts, WorkloadView
from perf_benchmark.datasets.preparation import PreparedDatasetStore, PreparedDatasetRef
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
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PreparedDataset:
    snapshot_id: str
    store_uri: str
    facts: PreparedDatasetFacts
    reference: PreparedDatasetRef = field(repr=False, compare=False)
    workload_view: WorkloadView
    media_store_uri: str | None = None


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
    ledger = PreparedDatasetStore.open_ledger(reference)
    workload_view = "session" if config.unit_kind == WorkloadUnitKind.SESSION.value else "request"
    unit_count = ledger.counts[
        "executable_session_population"
        if workload_view == "session"
        else "request_projection_candidates"
    ]
    if workload_view == "session":
        if isinstance(workload, FixedActiveSessionsConfig):
            active_capacity = workload.active_sessions
        elif isinstance(workload, SessionRequestRateConfig):
            active_capacity = workload.max_active_sessions
        else:
            raise TypeError("Session preparation requires a Session workload")
        source_sessions = ledger.counts.get("source_session_population", 0)
        executable_sessions = ledger.counts.get("executable_session_population", 0)
        if active_capacity > min(source_sessions, executable_sessions):
            _LOG.warning(
                "active_session_capacity_exceeds_population "
                "configured_capacity=%d source_session_population=%d "
                "executable_session_population=%d",
                active_capacity,
                source_sessions,
                executable_sessions,
            )
    route_kind = route.kind.value
    loader = ledger.diagnostics.get("loader", "unbound")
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
    facts = PreparedDatasetFacts(
        source_uri=str(getattr(route, "source_locator", None) or route_kind),
        source_hash=reference.artifact_identity,
        loader_identity=loader,
        profile_identity=profile,
        construction_identity="canonical-workload-construction@1",
        raw_count=ledger.counts.get("source_rows", 0),
        normalized_count=ledger.counts.get("accepted_canonical_records", 0),
        unit_count=unit_count,
        rejected_count=ledger.counts.get("rejected_records", 0),
        source_provenance=_source_provenance(config, ledger),
        diagnostics=DatasetDiagnostics(
            cache_status=reference.cache_status,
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
        snapshot_id,
        str(reference.location),
        facts,
        reference,
        WorkloadView(workload_view),
    )


def preparation_config(dataset, workload) -> DatasetPreparationConfig:
    session_workload = isinstance(
        workload, (FixedActiveSessionsConfig, SessionRequestRateConfig)
    )
    profile = dataset.profile
    return DatasetPreparationConfig(
        path=dataset.path,
        format=dataset.format,
        profile=profile,
        profile_settings=dataset.profile_settings,
        split=dataset.split,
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
        work_dir=dataset.work_dir,
        memory_budget_mb=dataset.memory_budget_mb,
        cache_policy=(
            "reuse"
            if getattr(dataset, "cache_policy", "reuse") is None
            else getattr(dataset, "cache_policy", "reuse")
        ),
    )


def _source_provenance(config, ledger) -> dict[str, object]:
    result: dict[str, object] = {
        "resource_locator": str(config.path or ""),
    }
    for name, value in sorted(ledger.diagnostics.items()):
        if name.startswith("source_"):
            result[name.removeprefix("source_")] = value
    result["provider"] = ledger.diagnostics.get("source_provider", "generated")
    result.pop("provider_attempts", None)
    if attempts := ledger.diagnostics.get("source_provider_attempts"):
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
