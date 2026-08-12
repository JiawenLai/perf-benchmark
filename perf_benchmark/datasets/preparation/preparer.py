from __future__ import annotations

import os
import json
import sqlite3
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from perf_benchmark.core.errors import ProfilePreparationError
from perf_benchmark.datasets.preparation import (
    CanonicalRecordStore,
    CanonicalWorkloadRecord,
    PreparationJournal,
    PreparedDatasetRef,
)
from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.datasets.preparation.profiles import ProfileDefinition
from perf_benchmark.datasets.preparation.profile_contract import (
    canonical_records,
    normalize_profile_batch,
)
from perf_benchmark.datasets.preparation.routes import ResolvedSourceRoute
from perf_benchmark.datasets.preparation.construction import (
    WorkloadConstruction,
    WorkloadUnitKind,
)
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation.generation import (
    generate_empirical_records,
    generate_text_token_records,
    generate_tokenizer_random_records,
)
from perf_benchmark.datasets.preparation.empirical import EmpiricalWorkloadModel
from perf_benchmark.datasets.preparation.routes import (
    ResolvedEmpiricalRandomRoute,
    ResolvedTextTokenRandomRoute,
    ResolvedTokenizerRandomRoute,
    ResolvedPreparationRoute,
    route_profile_binding,
)
from perf_benchmark.datasets.preparation import record_from_json, record_to_json
from perf_benchmark.datasets.preparation.cache import PreparedDatasetCache


class DatasetPreparer:
    """Execute resolved flat preparation routes and atomically publish canonical data."""

    def __init__(
        self,
        work_dir: str | os.PathLike[str],
        *,
        cache: PreparedDatasetCache | None = None,
    ) -> None:
        self.work_dir = Path(work_dir).resolve()
        self.cache = cache or PreparedDatasetCache(self.work_dir / "cache")

    def prepare(
        self,
        config,
        *,
        route: ResolvedPreparationRoute,
        global_seed: int,
        tokenizer: object | None = None,
        cache_policy: str | None = None,
    ) -> PreparedDatasetRef:
        """Execute one already resolved closed preparation route."""
        if not isinstance(route, ResolvedSourceRoute) and tokenizer is None:
            raise ValueError(f"tokenizer runtime is required for {route.kind.value} preparation")
        normalized_config = config.model_dump(mode="json")
        locator = getattr(route, "source_locator", None) or ""
        profile_binding = route_profile_binding(route)
        effective_cache_policy = cache_policy or config.cache_policy
        if hasattr(effective_cache_policy, "value"):
            effective_cache_policy = effective_cache_policy.value
        bypass_cache = effective_cache_policy == "run-scoped"
        destination = None
        if bypass_cache:
            run_scoped_root = self.work_dir / "run-scoped"
            run_scoped_root.mkdir(parents=True, exist_ok=True)
            destination = run_scoped_root / uuid.uuid4().hex
        lookup = self.cache.lookup(
            normalized_config,
            locator,
            global_seed,
            profile_binding,
            bypass=bypass_cache,
        )
        if lookup.reference is not None:
            return replace(lookup.reference, cache_status=lookup.status)
        if isinstance(route, ResolvedTokenizerRandomRoute):
            prepared = self.prepare_tokenizer_random(
                route,
                tokenizer=tokenizer,
                global_seed=global_seed,
                cache_status=lookup.status,
                destination=destination,
            )
        elif isinstance(route, ResolvedTextTokenRandomRoute):
            prepared = self.prepare_text_token_random(
                route,
                tokenizer=tokenizer,
                global_seed=global_seed,
                cache_status=lookup.status,
                destination=destination,
            )
        elif isinstance(route, ResolvedEmpiricalRandomRoute):
            prepared = self.prepare_empirical_random(
                route,
                tokenizer=tokenizer,
                global_seed=global_seed,
                cache_status=lookup.status,
                destination=destination,
            )
        else:
            assert route.source_locator is not None
            prepared = self.prepare_source(
                route.source_locator,
                route,
                cache_status=lookup.status,
                destination=destination,
            )
        prepared = replace(prepared, cache_status=lookup.status)
        if not bypass_cache:
            self.cache.store(
                normalized_config, locator, global_seed, profile_binding, prepared
            )
            cached = self.cache.lookup(
                normalized_config, locator, global_seed, profile_binding
            )
            if cached.reference is not None:
                return replace(cached.reference, cache_status=lookup.status)
        return prepared

    @staticmethod
    def release(reference: PreparedDatasetRef, *, cache_policy: str = "reuse") -> None:
        """Release a run-scoped artifact without touching reusable cache entries."""
        if hasattr(cache_policy, "value"):
            cache_policy = cache_policy.value
        if cache_policy != "run-scoped":
            return
        import shutil

        shutil.rmtree(reference.location, ignore_errors=True)

    def prepare_source(
        self,
        source: str | os.PathLike[str],
        route: ResolvedSourceRoute,
        *,
        destination: str | os.PathLike[str] | None = None,
        cache_status: str | None = None,
    ) -> PreparedDatasetRef:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        journal = PreparationJournal()
        journal.diagnostic("route", route.kind.value)
        if cache_status is not None:
            journal.diagnostic("cache", cache_status)

        profile_definition = route.profile.definition
        if not isinstance(profile_definition, ProfileDefinition):
            raise TypeError("resolved Profile Slot does not contain a Profile Definition")
        journal.diagnostic("loader", f"{DatasetLoader.name}@{DatasetLoader.version}")
        journal.diagnostic("profile", f"{profile_definition.name}@{profile_definition.version}")

        loader = DatasetLoader(
            memory_bytes=route.memory_budget_mb * 1024 * 1024,
            format=route.format,
        )
        cleanup = ExitStack()
        cleanup_failures: list[BaseException] = []
        self._register_close(cleanup, loader, cleanup_failures)
        primary_error: BaseException | None = None
        try:
            try:
                normalizer = route.profile.instantiate()
            except BaseException as error:
                raise ProfilePreparationError(
                    f"{profile_definition.name}@{profile_definition.version}",
                    error,
                    code="profile_construction_failed",
                    stage="profile_construction",
                ) from None
            self._register_close(cleanup, normalizer, cleanup_failures)
            try:
                normalizer = profile_definition.validate_normalizer(normalizer)
            except BaseException as error:
                raise ProfilePreparationError(
                    f"{profile_definition.name}@{profile_definition.version}",
                    error,
                    code="profile_construction_failed",
                    stage="profile_construction",
                ) from None
            identity_path = self._identity_database()
            self._register_cleanup(
                cleanup,
                cleanup_failures,
                identity_path.unlink,
                missing_ok=True,
            )
            connection = sqlite3.connect(identity_path)
            self._register_cleanup(cleanup, cleanup_failures, connection.close)
            connection.execute("CREATE TABLE identities (source_request_id TEXT PRIMARY KEY)")
            records = self._canonical_records(
                source,
                loader=loader,
                normalizer=normalizer,
                profile_identity=f"{profile_definition.name}@{profile_definition.version}",
                capabilities=profile_definition.capabilities,
                unit_kind=route.unit_kind,
                connection=connection,
                journal=journal,
            )
            return CanonicalRecordStore.publish(
                target,
                records=records,
                journal=journal,
                construction=WorkloadConstruction(
                    WorkloadView.SESSION
                    if route.unit_kind == WorkloadUnitKind.SESSION.value
                    else WorkloadView.REQUEST
                ),
            )
        except BaseException as error:
            primary_error = error
            raise
        finally:
            cleanup.close()
            if cleanup_failures:
                if primary_error is not None:
                    primary_error.cleanup_failures = tuple(cleanup_failures)
                    if add_note := getattr(primary_error, "add_note", None):
                        add_note(
                            f"preparation cleanup failed; count={len(cleanup_failures)}"
                        )
                else:
                    error = ProfilePreparationError(
                        f"{profile_definition.name}@{profile_definition.version}",
                        cleanup_failures[0],
                        code="profile_cleanup_failed",
                        stage="profile_cleanup",
                    )
                    error.cleanup_failures = tuple(cleanup_failures)
                    raise error from None

    def prepare_tokenizer_random(
        self,
        route: ResolvedTokenizerRandomRoute,
        *,
        tokenizer: object,
        global_seed: int,
        destination: str | os.PathLike[str] | None = None,
        cache_status: str | None = None,
    ) -> PreparedDatasetRef:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        journal = PreparationJournal()
        journal.diagnostic("route", route.kind.value)
        if cache_status is not None:
            journal.diagnostic("cache", cache_status)
        journal.diagnostic("tokenizer", str(getattr(tokenizer, "name", tokenizer)))
        descriptor, generated_path = tempfile.mkstemp(
            prefix="generated-canonical-", suffix=".jsonl", dir=self.work_dir
        )
        os.close(descriptor)
        count = 0
        try:
            with open(generated_path, "w", encoding="utf-8") as stream:
                for record in generate_tokenizer_random_records(
                    route, tokenizer, global_seed=global_seed
                ):
                    stream.write(record_to_json(record))
                    stream.write("\n")
                    count += 1
            journal.record_count("generated", count)
            journal.record_count("canonical", count)
            journal.record_count("rejected", 0)
            with open(generated_path, "r", encoding="utf-8") as stream:
                return CanonicalRecordStore.publish(
                    target,
                    records=(record_from_json(line) for line in stream if line.strip()),
                    journal=journal,
                    construction=WorkloadConstruction(_workload_view(route.unit_kind)),
                )
        finally:
            os.unlink(generated_path)

    def prepare_text_token_random(
        self,
        route: ResolvedTextTokenRandomRoute,
        *,
        tokenizer: object,
        global_seed: int,
        destination: str | os.PathLike[str] | None = None,
        cache_status: str | None = None,
    ) -> PreparedDatasetRef:
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        source_destination = target.parent / f".{target.name}-normalized-source"
        source_ref = self.prepare_source(
            route.source_locator,
            replace(route, unit_kind="independent", conversation_partition=None),
            destination=source_destination,
        )
        try:
            source_journal = CanonicalRecordStore.open_journal(source_ref)
            generated = generate_text_token_records(
                route,
                CanonicalRecordStore.open_records(source_ref),
                tokenizer,
                global_seed=global_seed,
            )
            journal = PreparationJournal()
            journal.diagnostic("route", route.kind.value)
            if cache_status is not None:
                journal.diagnostic("cache", cache_status)
            journal.record_count("source_canonical", source_journal.counts["canonical"])
            journal.record_count("generated", 0)
            journal.record_count("canonical", 0)
            journal.record_count("rejected", 0)
            return CanonicalRecordStore.publish(
                target,
                records=self._count_generated(generated, journal),
                journal=journal,
                construction=WorkloadConstruction(_workload_view(route.unit_kind)),
            )
        finally:
            if source_destination.exists():
                import shutil

                shutil.rmtree(source_destination)

    def prepare_empirical_random(
        self,
        route,
        *,
        tokenizer: object,
        global_seed: int,
        destination: str | os.PathLike[str] | None = None,
        cache_status: str | None = None,
    ) -> PreparedDatasetRef:
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        source_destination = target.parent / f".{target.name}-empirical-source"
        source_ref = self.prepare_source(
            route.source_locator,
            route,
            destination=source_destination,
        )
        try:
            source_journal = CanonicalRecordStore.open_journal(source_ref)
            model = EmpiricalWorkloadModel.build(
                self._empirical_model_records(
                    source_ref, WorkloadUnitKind(route.unit_kind)
                ),
                input_kind=route.input_kind,
                unit_kind=WorkloadUnitKind(route.unit_kind),
                sample_limit=route.generation.sample_limit,
                max_turns=route.generation.max_turns,
                tokenizer=tokenizer,
            )
            generated = generate_empirical_records(
                route, model, tokenizer, global_seed=global_seed
            )
            journal = PreparationJournal()
            journal.diagnostic("route", route.kind.value)
            if cache_status is not None:
                journal.diagnostic("cache", cache_status)
            journal.diagnostic("model_version", model.version)
            journal.diagnostic("model_summary", json.dumps(model.summary(), separators=(",", ":")))
            journal.record_count("source_canonical", source_journal.counts["canonical"])
            journal.record_count("generated", 0)
            journal.record_count("canonical", 0)
            journal.record_count("rejected", 0)
            return CanonicalRecordStore.publish(
                target,
                records=self._count_generated(generated, journal),
                journal=journal,
                construction=WorkloadConstruction(_workload_view(route.unit_kind)),
            )
        finally:
            if source_destination.exists():
                import shutil

                shutil.rmtree(source_destination)

    def _canonical_records(
        self,
        source: str | os.PathLike[str],
        *,
        loader: object,
        normalizer: object,
        profile_identity: str,
        capabilities: object,
        unit_kind: str,
        connection: sqlite3.Connection,
        journal: PreparationJournal,
    ) -> Iterator[CanonicalWorkloadRecord]:
        previous_source_order = -1
        for input_batch in loader.load(source):
            journal.increment("loaded", input_batch.records.num_rows)
            try:
                normalized = normalize_profile_batch(
                    normalizer,
                    input_batch,
                    profile_identity,
                    capabilities=capabilities,
                    unit_kind=unit_kind,
                )
                for rejection in normalized.rejections:
                    journal.reject(rejection)
                    journal.increment("rejected")
                for output_batch in normalized.batches:
                    for record in canonical_records(output_batch):
                        if record.source_order < previous_source_order:
                            raise ValueError(
                                "Profile output source order must be deterministic across batches"
                            )
                        previous_source_order = record.source_order
                        try:
                            connection.execute(
                                "INSERT INTO identities(source_request_id) VALUES (?)",
                                (record.source_request_id,),
                            )
                        except sqlite3.IntegrityError as error:
                            raise ValueError(
                                "duplicate source request identity"
                            ) from error
                        journal.increment("canonical")
                        yield record
            except ProfilePreparationError:
                raise
            except BaseException as error:
                raise ProfilePreparationError(
                    profile_identity,
                    error,
                    code="profile_normalization_failed",
                    stage="profile_normalization",
                ) from None
        journal.counts.setdefault("loaded", 0)
        journal.counts.setdefault("canonical", 0)
        journal.counts.setdefault("rejected", 0)
        acquired = getattr(loader, "last_acquired", None)
        if acquired is not None:
            journal.diagnostic("source_provider", acquired.provider)
            if acquired.resolved_revision:
                journal.diagnostic("source_resolved_revision", acquired.resolved_revision)
            for name, value in (acquired.integrity or {}).items():
                journal.diagnostic(f"source_{name}", value)
        attempts = getattr(loader, "attempts", ())
        if attempts:
            journal.diagnostic(
                "source_provider_attempts",
                json.dumps(attempts, separators=(",", ":")),
            )
        plan = getattr(loader, "last_plan", None)
        if plan is not None:
            journal.diagnostic("source_format", plan.format)
            journal.diagnostic("source_loading_memory_bytes", plan.memory_bytes)
            journal.diagnostic("source_loading_batch_rows", plan.batch_rows)
            journal.diagnostic("source_loading_batch_bytes", plan.batch_bytes)
            journal.diagnostic("source_loading_file_count", plan.file_count)
            journal.diagnostic("source_loading_file_window", plan.file_window)
            journal.diagnostic(
                "source_loading_file_concurrency", plan.file_concurrency
            )
            journal.diagnostic(
                "source_loading_provider_buffer_rows", plan.provider_buffer_rows
            )

    @staticmethod
    def _count_generated(records, journal):
        for record in records:
            journal.increment("generated")
            journal.increment("canonical")
            yield record

    @staticmethod
    def _empirical_model_records(source_ref, unit_kind: WorkloadUnitKind):
        if unit_kind is WorkloadUnitKind.INDEPENDENT:
            yield from CanonicalRecordStore.open_records(source_ref)
            return
        for candidate in CanonicalRecordStore.open_candidates(source_ref):
            for ordinal, record in enumerate(
                CanonicalRecordStore.open_candidate_records(
                    source_ref, candidate.candidate_id
                )
            ):
                yield replace(
                    record,
                    conversation_key=candidate.candidate_id,
                    turn_ordinal=ordinal,
                )

    def _identity_database(self) -> Path:
        descriptor, name = tempfile.mkstemp(prefix="canonical-identities-", suffix=".sqlite3", dir=self.work_dir)
        os.close(descriptor)
        return Path(name)

    @staticmethod
    def _register_close(
        cleanup: ExitStack,
        instance: object,
        failures: list[BaseException],
    ) -> None:
        close = getattr(instance, "close", None)
        if callable(close):
            DatasetPreparer._register_cleanup(cleanup, failures, close)

    @staticmethod
    def _register_cleanup(
        cleanup: ExitStack,
        failures: list[BaseException],
        callback,
        /,
        *args,
        **kwargs,
    ) -> None:
        def run() -> None:
            try:
                callback(*args, **kwargs)
            except BaseException as error:
                failures.append(error)

        cleanup.callback(run)


def _workload_view(unit_kind: str) -> WorkloadView:
    return (
        WorkloadView.SESSION
        if unit_kind == WorkloadUnitKind.SESSION.value
        else WorkloadView.REQUEST
    )


__all__ = ["DatasetPreparer"]
