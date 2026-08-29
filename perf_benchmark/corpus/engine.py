from __future__ import annotations

import os
import json
import logging
import uuid
from collections.abc import Iterator, Mapping
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from perf_benchmark.core.errors import DatasetProviderError
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.corpus.records import Corpus, Sample
from perf_benchmark.datasets.preparation import PreparationLedger, PreparedDatasetStore
from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.corpus.normalization import (
    canonical_records,
    normalize_batch,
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
)
from perf_benchmark.datasets.preparation.cache import PreparedDatasetCache

_LOG = logging.getLogger(__name__)


class CorpusEngine:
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
        dataset_identity: Mapping[str, object],
    ) -> Corpus:
        """Execute one already resolved closed preparation route."""
        _LOG.info(
            "corpus_prepare_begin route=%s cache_policy=%s",
            route.kind.value,
            cache_policy or config.cache_policy,
        )
        if not isinstance(route, ResolvedSourceRoute) and tokenizer is None:
            raise ValueError(f"tokenizer runtime is required for {route.kind.value} preparation")
        normalized_config = config.model_dump(mode="json")
        locator = getattr(route, "source_locator", None) or ""
        dataset_identity_hash = canonical_hash(dict(dataset_identity))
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
            dataset_identity,
            bypass=bypass_cache,
        )
        if lookup.reference is not None:
            _LOG.debug(
                "corpus_cache_hit status=%s location=%s",
                lookup.status,
                lookup.reference.location,
            )
            return replace(lookup.reference, cache_status=lookup.status)
        if isinstance(route, ResolvedTokenizerRandomRoute):
            prepared = self.prepare_tokenizer_random(
                route,
                tokenizer=tokenizer,
                global_seed=global_seed,
                cache_status=lookup.status,
                destination=destination,
                dataset_identity=dataset_identity_hash,
            )
        elif isinstance(route, ResolvedTextTokenRandomRoute):
            prepared = self.prepare_text_token_random(
                route,
                tokenizer=tokenizer,
                global_seed=global_seed,
                cache_status=lookup.status,
                destination=destination,
                dataset_identity=dataset_identity_hash,
            )
        elif isinstance(route, ResolvedEmpiricalRandomRoute):
            prepared = self.prepare_empirical_random(
                route,
                tokenizer=tokenizer,
                global_seed=global_seed,
                cache_status=lookup.status,
                destination=destination,
                dataset_identity=dataset_identity_hash,
            )
        else:
            assert route.source_locator is not None
            _LOG.info("corpus_source_begin locator=%s", route.source_locator)
            prepared = self.prepare_source(
                route.source_locator,
                route,
                cache_status=lookup.status,
                destination=destination,
                dataset_identity=dataset_identity_hash,
            )
        prepared = replace(prepared, cache_status=lookup.status)
        if not bypass_cache:
            self.cache.store(normalized_config, locator, global_seed, dataset_identity, prepared)
            cached = self.cache.lookup(normalized_config, locator, global_seed, dataset_identity)
            if cached.reference is not None:
                return replace(cached.reference, cache_status=lookup.status)
        return prepared

    @staticmethod
    def release(reference: Corpus, *, cache_policy: str = "reuse") -> None:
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
        dataset_identity: str,
    ) -> Corpus:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        ledger = PreparationLedger(work_dir=self.work_dir)
        ledger.diagnostic("route", route.kind.value)
        if cache_status is not None:
            ledger.diagnostic("cache", cache_status)

        provider = route.dataset
        capabilities = provider.capabilities
        factory = provider.create_normalizer
        if capabilities is None or factory is None:
            raise TypeError("source route does not contain a normalizing Dataset Provider")
        ledger.diagnostic("dataset", dataset_identity)

        loader = DatasetLoader(
            memory_bytes=route.memory_budget_mb * 1024 * 1024,
            format=route.format,
            split=route.split,
        )
        cleanup = ExitStack()
        cleanup_failures: list[BaseException] = []
        self._register_close(cleanup, loader, cleanup_failures)
        primary_error: BaseException | None = None
        try:
            try:
                normalizer = factory()
            except BaseException as error:
                raise DatasetProviderError(
                    dataset_identity,
                    error,
                    code="dataset_normalizer_construction_failed",
                    stage="dataset_normalizer_construction",
                ) from None
            self._register_close(cleanup, normalizer, cleanup_failures)
            try:
                if not callable(getattr(normalizer, "normalize", None)):
                    raise TypeError("Dataset Provider normalizer must define normalize()")
            except BaseException as error:
                raise DatasetProviderError(
                    dataset_identity,
                    error,
                    code="dataset_normalizer_construction_failed",
                    stage="dataset_normalizer_construction",
                ) from None
            records = self._samples(
                source,
                loader=loader,
                normalizer=normalizer,
                dataset_identity=dataset_identity,
                capabilities=capabilities,
                unit_kind=route.unit_kind,
                ledger=ledger,
            )
            try:
                return PreparedDatasetStore.publish(
                    target,
                    records=records,
                    ledger=ledger,
                    memory_budget_mb=route.memory_budget_mb,
                )
            except ValueError as error:
                if "duplicate source request identity" not in str(error):
                    raise
                raise DatasetProviderError(
                    dataset_identity,
                    error,
                    code="dataset_normalization_failed",
                    stage="dataset_normalization",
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
                        add_note(f"preparation cleanup failed; count={len(cleanup_failures)}")
                else:
                    error = DatasetProviderError(
                        dataset_identity,
                        cleanup_failures[0],
                        code="dataset_normalizer_cleanup_failed",
                        stage="dataset_normalizer_cleanup",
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
        dataset_identity: str,
    ) -> Corpus:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        ledger = PreparationLedger(work_dir=self.work_dir)
        ledger.diagnostic("route", route.kind.value)
        if cache_status is not None:
            ledger.diagnostic("cache", cache_status)
        ledger.diagnostic("tokenizer", str(getattr(tokenizer, "name", tokenizer)))
        ledger.diagnostic("global_seed", global_seed)
        ledger.diagnostic(
            "generation_config",
            json.dumps(
                route.generation.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
            ),
        )
        ledger.record_count("source_rows", route.generation.count)
        ledger.record_count("accepted_canonical_records", 0)
        ledger.record_count("rejected_records", 0)
        return PreparedDatasetStore.publish(
            target,
            records=self._count_generated(
                generate_tokenizer_random_records(route, tokenizer, global_seed=global_seed),
                ledger,
            ),
            ledger=ledger,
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
        dataset_identity: str,
    ) -> Corpus:
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        source_destination = target.parent / f".{target.name}-normalized-source"
        source_ref = self.prepare_source(
            route.source_locator,
            replace(route, unit_kind="independent"),
            destination=source_destination,
            dataset_identity=dataset_identity,
        )
        try:
            source_ledger = PreparedDatasetStore.open_ledger(source_ref)
            generated = generate_text_token_records(
                route,
                PreparedDatasetStore.open_records(source_ref),
                tokenizer,
                global_seed=global_seed,
            )
            ledger = PreparationLedger(work_dir=self.work_dir)
            ledger.diagnostic("route", route.kind.value)
            ledger.diagnostic("global_seed", global_seed)
            ledger.diagnostic(
                "generation_config",
                json.dumps(
                    route.generation.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
                ),
            )
            if cache_status is not None:
                ledger.diagnostic("cache", cache_status)
            ledger.record_count("source_rows", source_ledger.counts["accepted_canonical_records"])
            ledger.record_count("accepted_canonical_records", 0)
            ledger.record_count("rejected_records", 0)
            return PreparedDatasetStore.publish(
                target,
                records=self._count_generated(generated, ledger),
                ledger=ledger,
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
        dataset_identity: str,
    ) -> Corpus:
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        source_destination = target.parent / f".{target.name}-empirical-source"
        source_ref = self.prepare_source(
            route.source_locator,
            route,
            destination=source_destination,
            dataset_identity=dataset_identity,
        )
        try:
            source_ledger = PreparedDatasetStore.open_ledger(source_ref)
            analysis_artifact = None
            analysis_path = getattr(route.generation, "analysis_artifact", None)
            if analysis_path is not None:
                analysis_artifact = load_analysis_artifact(analysis_path)
            model = EmpiricalWorkloadModel.build(
                source_ref.location / PreparedDatasetStore.CANONICAL_NAME,
                input_kind=route.input_kind,
                unit_kind=WorkloadUnitKind(route.unit_kind),
                sample_limit=route.generation.sample_limit,
                max_turns=route.generation.max_turns,
                tokenizer=tokenizer,
            )
            generated = generate_empirical_records(route, model, tokenizer, global_seed=global_seed)
            ledger = PreparationLedger(work_dir=self.work_dir)
            ledger.diagnostic("route", route.kind.value)
            ledger.diagnostic("global_seed", global_seed)
            ledger.diagnostic(
                "generation_config",
                json.dumps(
                    route.generation.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
                ),
            )
            if cache_status is not None:
                ledger.diagnostic("cache", cache_status)
            ledger.diagnostic("model_version", model.version)
            ledger.diagnostic("model_summary", json.dumps(model.summary(), separators=(",", ":")))
            if analysis_artifact is not None:
                analyzer = analysis_artifact["analyzer"]
                ledger.diagnostic("analysis_artifact", analysis_artifact["artifact_identity"])
                ledger.diagnostic("analysis_algorithm", analyzer["algorithm"])
                ledger.diagnostic(
                    "analysis_input_fingerprint", analyzer.get("input_fingerprint", "")
                )
                ledger.diagnostic("analysis_features", json.dumps(analyzer.get("features", ())))
            ledger.record_count("source_rows", source_ledger.counts["accepted_canonical_records"])
            ledger.record_count("accepted_canonical_records", 0)
            ledger.record_count("rejected_records", 0)
            return PreparedDatasetStore.publish(
                target,
                records=self._count_generated(generated, ledger),
                ledger=ledger,
            )
        finally:
            if source_destination.exists():
                import shutil

                shutil.rmtree(source_destination)

    def _samples(
        self,
        source: str | os.PathLike[str],
        *,
        loader: object,
        normalizer: object,
        dataset_identity: str,
        capabilities: object,
        unit_kind: str,
        ledger: PreparationLedger,
    ) -> Iterator[Sample]:
        previous_source_order = -1
        for input_batch in loader.load(source):
            ledger.increment("source_rows", input_batch.records.num_rows)
            try:
                normalized = normalize_batch(
                    normalizer,
                    input_batch,
                    dataset_identity,
                    capabilities=capabilities,
                    unit_kind=unit_kind,
                )
                for rejection in normalized.rejections:
                    ledger.reject(rejection)
                    ledger.increment("rejected_records")
                for output_batch in normalized.batches:
                    for record in canonical_records(output_batch):
                        if record.source_order < previous_source_order:
                            raise ValueError(
                                "Normalizer output source order must be deterministic across batches"
                            )
                        previous_source_order = record.source_order
                        ledger.increment("accepted_canonical_records")
                        yield record
            except DatasetProviderError:
                raise
            except BaseException as error:
                raise DatasetProviderError(
                    dataset_identity,
                    error,
                    code="dataset_normalization_failed",
                    stage="dataset_normalization",
                ) from None
        ledger.counts.setdefault("source_rows", 0)
        ledger.counts.setdefault("accepted_canonical_records", 0)
        ledger.counts.setdefault("rejected_records", 0)
        acquired = getattr(loader, "last_acquired", None)
        if acquired is not None:
            ledger.diagnostic("source_provider", acquired.provider)
            if acquired.resolved_revision:
                ledger.diagnostic("source_resolved_revision", acquired.resolved_revision)
            for name, value in (acquired.integrity or {}).items():
                ledger.diagnostic(f"source_{name}", value)
        attempts = getattr(loader, "attempts", ())
        if attempts:
            ledger.diagnostic(
                "source_provider_attempts",
                json.dumps(attempts, separators=(",", ":")),
            )
        plan = getattr(loader, "last_plan", None)
        if plan is not None:
            ledger.diagnostic("source_format", plan.format)
            ledger.diagnostic("source_loading_memory_bytes", plan.memory_bytes)
            ledger.diagnostic("source_loading_batch_rows", plan.batch_rows)
            ledger.diagnostic("source_loading_batch_bytes", plan.batch_bytes)
            ledger.diagnostic("source_loading_file_count", plan.file_count)
            ledger.diagnostic("source_loading_file_window", plan.file_window)
            ledger.diagnostic("source_loading_file_concurrency", plan.file_concurrency)
            ledger.diagnostic("source_loading_provider_buffer_rows", plan.provider_buffer_rows)
        loader_name = getattr(loader, "name", None)
        loader_version = getattr(loader, "version", None)
        if loader_name and loader_version:
            ledger.diagnostic("loader", f"{loader_name}@{loader_version}")

    @staticmethod
    def _count_generated(records, ledger):
        count = 0
        for record in records:
            count += 1
            ledger.increment("accepted_canonical_records")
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
            CorpusEngine._register_cleanup(cleanup, failures, close)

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


__all__ = ["CorpusEngine"]
