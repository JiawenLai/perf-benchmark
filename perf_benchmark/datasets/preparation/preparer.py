from __future__ import annotations

import os
import json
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
from perf_benchmark.datasets.preparation.construction import WorkloadUnitKind
from perf_benchmark.datasets.preparation.generation import (
    generate_empirical_records,
    generate_text_token_records,
    generate_tokenizer_random_records,
)
from perf_benchmark.datasets.preparation.empirical import EmpiricalWorkloadModel
from perf_benchmark.datasets.preparation.analysis import load_analysis_artifact
from perf_benchmark.datasets.preparation.routes import (
    ResolvedEmpiricalRandomRoute,
    ResolvedTextTokenRandomRoute,
    ResolvedTokenizerRandomRoute,
    ResolvedPreparationRoute,
    route_profile_binding,
)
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
        journal = PreparationJournal(work_dir=self.work_dir)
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
            records = self._canonical_records(
                source,
                loader=loader,
                normalizer=normalizer,
                profile_identity=f"{profile_definition.name}@{profile_definition.version}",
                capabilities=profile_definition.capabilities,
                unit_kind=route.unit_kind,
                journal=journal,
            )
            try:
                return CanonicalRecordStore.publish(
                    target,
                    records=records,
                    journal=journal,
                    memory_budget_mb=route.memory_budget_mb,
                )
            except ValueError as error:
                if "duplicate source request identity" not in str(error):
                    raise
                raise ProfilePreparationError(
                    f"{profile_definition.name}@{profile_definition.version}",
                    error,
                    code="profile_normalization_failed",
                    stage="profile_normalization",
                ) from None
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
        journal = PreparationJournal(work_dir=self.work_dir)
        journal.diagnostic("route", route.kind.value)
        if cache_status is not None:
            journal.diagnostic("cache", cache_status)
        journal.diagnostic("tokenizer", str(getattr(tokenizer, "name", tokenizer)))
        journal.diagnostic("global_seed", global_seed)
        journal.diagnostic(
            "generation_config",
            json.dumps(route.generation.model_dump(mode="json"), sort_keys=True, separators=(",", ":")),
        )
        journal.record_count("source_rows", route.generation.count)
        journal.record_count("accepted_canonical_records", 0)
        journal.record_count("rejected_records", 0)
        return CanonicalRecordStore.publish(
            target,
            records=self._count_generated(
                generate_tokenizer_random_records(route, tokenizer, global_seed=global_seed),
                journal,
            ),
            journal=journal,
            memory_budget_mb=route.memory_budget_mb,
        )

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
            replace(route, unit_kind="independent"),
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
            journal = PreparationJournal(work_dir=self.work_dir)
            journal.diagnostic("route", route.kind.value)
            journal.diagnostic("global_seed", global_seed)
            journal.diagnostic(
                "generation_config",
                json.dumps(route.generation.model_dump(mode="json"), sort_keys=True, separators=(",", ":")),
            )
            if cache_status is not None:
                journal.diagnostic("cache", cache_status)
            journal.record_count(
                "source_rows", source_journal.counts["accepted_canonical_records"]
            )
            journal.record_count("accepted_canonical_records", 0)
            journal.record_count("rejected_records", 0)
            return CanonicalRecordStore.publish(
                target,
                records=self._count_generated(generated, journal),
                journal=journal,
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
            analysis_artifact = None
            analysis_path = getattr(route.generation, "analysis_artifact", None)
            if analysis_path is not None:
                analysis_artifact = load_analysis_artifact(analysis_path)
            model = EmpiricalWorkloadModel.build(
                source_ref.location / CanonicalRecordStore.CANONICAL_NAME,
                input_kind=route.input_kind,
                unit_kind=WorkloadUnitKind(route.unit_kind),
                sample_limit=route.generation.sample_limit,
                max_turns=route.generation.max_turns,
                tokenizer=tokenizer,
            )
            generated = generate_empirical_records(
                route, model, tokenizer, global_seed=global_seed
            )
            journal = PreparationJournal(work_dir=self.work_dir)
            journal.diagnostic("route", route.kind.value)
            journal.diagnostic("global_seed", global_seed)
            journal.diagnostic(
                "generation_config",
                json.dumps(route.generation.model_dump(mode="json"), sort_keys=True, separators=(",", ":")),
            )
            if cache_status is not None:
                journal.diagnostic("cache", cache_status)
            journal.diagnostic("model_version", model.version)
            journal.diagnostic("model_summary", json.dumps(model.summary(), separators=(",", ":")))
            if analysis_artifact is not None:
                analyzer = analysis_artifact["analyzer"]
                journal.diagnostic("analysis_artifact", analysis_artifact["artifact_identity"])
                journal.diagnostic("analysis_algorithm", analyzer["algorithm"])
                journal.diagnostic("analysis_input_fingerprint", analyzer.get("input_fingerprint", ""))
                journal.diagnostic("analysis_features", json.dumps(analyzer.get("features", ())))
            journal.record_count(
                "source_rows", source_journal.counts["accepted_canonical_records"]
            )
            journal.record_count("accepted_canonical_records", 0)
            journal.record_count("rejected_records", 0)
            return CanonicalRecordStore.publish(
                target,
                records=self._count_generated(generated, journal),
                journal=journal,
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
        journal: PreparationJournal,
    ) -> Iterator[CanonicalWorkloadRecord]:
        previous_source_order = -1
        for input_batch in loader.load(source):
            journal.increment("source_rows", input_batch.records.num_rows)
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
                    journal.increment("rejected_records")
                for output_batch in normalized.batches:
                    for record in canonical_records(output_batch):
                        if record.source_order < previous_source_order:
                            raise ValueError(
                                "Profile output source order must be deterministic across batches"
                            )
                        previous_source_order = record.source_order
                        journal.increment("accepted_canonical_records")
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
        journal.counts.setdefault("source_rows", 0)
        journal.counts.setdefault("accepted_canonical_records", 0)
        journal.counts.setdefault("rejected_records", 0)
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
        count = 0
        for record in records:
            count += 1
            journal.increment("accepted_canonical_records")
            yield record
        if count == 0:
            raise ValueError("generation produced no canonical records")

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


__all__ = ["DatasetPreparer"]
