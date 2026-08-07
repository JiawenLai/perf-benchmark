from __future__ import annotations

import os
import sqlite3
import tempfile
from collections.abc import Iterator
from pathlib import Path

from perf_benchmark.datasets.preparation import (
    CanonicalWorkloadRecord,
    PreparationJournal,
    PreparedDatasetRef,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.loaders import LoaderDefinition
from perf_benchmark.datasets.preparation.profiles import ProfileDefinition
from perf_benchmark.datasets.preparation.routes import ResolvedSourceRoute
from perf_benchmark.datasets.preparation.construction import WorkloadConstructor, WorkloadUnitKind
from perf_benchmark.datasets.preparation.generation import (
    generate_text_token_records,
    generate_tokenizer_random_records,
)
from perf_benchmark.datasets.preparation.empirical import EmpiricalWorkloadModel
from perf_benchmark.datasets.preparation.configuration import derive_preparation_intent
from perf_benchmark.datasets.preparation.profiles import DatasetProbe
from perf_benchmark.datasets.preparation.routes import (
    ResolvedEmpiricalRandomRoute,
    ResolvedTextTokenRandomRoute,
    ResolvedTokenizerRandomRoute,
    resolve_preparation_route,
)
from perf_benchmark.datasets.preparation import record_from_json, record_to_json


class DatasetPreparer:
    """Execute resolved flat preparation routes and atomically publish canonical data."""

    def __init__(self, work_dir: str | os.PathLike[str]) -> None:
        self.work_dir = Path(work_dir).resolve()

    def prepare(self, config, *, tokenizer: object | None = None) -> PreparedDatasetRef:
        """Derive, resolve, and execute one closed preparation route."""
        intent = derive_preparation_intent(config)
        probe = None
        if intent.source_locator is not None and intent.profile_request == "auto":
            loaders = __import__(
                "perf_benchmark.datasets.preparation.loaders",
                fromlist=["LoaderCatalog"],
            ).LoaderCatalog.discover()
            definition = loaders.resolve(
                "local-json" if intent.loader_request == "auto" else intent.loader_request
            )
            loader = definition.create(
                {
                    "batch_rows": intent.ingest_batch_rows,
                    "batch_bytes": intent.ingest_batch_bytes,
                    **dict(intent.loader_settings),
                }
            )
            sample = []
            for batch in loader.load(intent.source_locator):
                sample.extend(batch.records)
                if len(sample) >= 32:
                    break
            probe = DatasetProbe(tuple(sample[:32]))
        route = resolve_preparation_route(intent, probe=probe)
        if isinstance(route, ResolvedTokenizerRandomRoute):
            if tokenizer is None:
                raise ValueError("tokenizer runtime is required for tokenizer-random preparation")
            return self.prepare_tokenizer_random(route, tokenizer=tokenizer)
        if isinstance(route, ResolvedTextTokenRandomRoute):
            if tokenizer is None:
                raise ValueError("tokenizer runtime is required for text-token-random preparation")
            return self.prepare_text_token_random(route, tokenizer=tokenizer)
        if isinstance(route, ResolvedEmpiricalRandomRoute):
            if tokenizer is None:
                raise ValueError("tokenizer runtime is required for empirical-random preparation")
            return self.prepare_empirical_random(route, tokenizer=tokenizer)
        assert intent.source_locator is not None
        return self.prepare_source(intent.source_locator, route)

    def prepare_source(
        self,
        source: str | os.PathLike[str],
        route: ResolvedSourceRoute,
        *,
        destination: str | os.PathLike[str] | None = None,
    ) -> PreparedDatasetRef:
        self._require_independent(route.unit_kind)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        journal = PreparationJournal()
        journal.diagnostic("route", route.kind.value)

        loader_definition = route.loader.definition
        profile_definition = route.profile.definition
        if not isinstance(loader_definition, LoaderDefinition):
            raise TypeError("resolved Loader Slot does not contain a Loader Definition")
        if not isinstance(profile_definition, ProfileDefinition):
            raise TypeError("resolved Profile Slot does not contain a Profile Definition")
        journal.diagnostic("loader", f"{loader_definition.name}@{loader_definition.version}")
        journal.diagnostic("profile", f"{profile_definition.name}@{profile_definition.version}")

        loader = loader_definition.create(route.loader.settings)
        normalizer = profile_definition.create(route.profile.settings)
        identity_path = self._identity_database()
        connection = sqlite3.connect(identity_path)
        connection.execute("CREATE TABLE identities (source_request_id TEXT PRIMARY KEY)")
        try:
            records = self._canonical_records(
                source,
                loader=loader,
                normalizer=normalizer,
                connection=connection,
                journal=journal,
            )
            return PreparedDatasetStore.publish(target, records=records, journal=journal)
        finally:
            connection.close()
            identity_path.unlink(missing_ok=True)
            for instance in (normalizer, loader):
                close = getattr(instance, "close", None)
                if callable(close):
                    close()

    def prepare_tokenizer_random(
        self,
        route: ResolvedTokenizerRandomRoute,
        *,
        tokenizer: object,
        destination: str | os.PathLike[str] | None = None,
    ) -> PreparedDatasetRef:
        self._require_independent(route.unit_kind)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        target = Path(destination).resolve() if destination else self.work_dir / "prepared"
        journal = PreparationJournal()
        journal.diagnostic("route", route.kind.value)
        journal.diagnostic("tokenizer", str(getattr(route.tokenizer, "name", route.tokenizer)))
        descriptor, generated_path = tempfile.mkstemp(
            prefix="generated-canonical-", suffix=".jsonl", dir=self.work_dir
        )
        os.close(descriptor)
        count = 0
        try:
            with open(generated_path, "w", encoding="utf-8") as stream:
                for record in generate_tokenizer_random_records(route, tokenizer):
                    stream.write(record_to_json(record))
                    stream.write("\n")
                    count += 1
            journal.record_count("generated", count)
            journal.record_count("canonical", count)
            journal.record_count("rejected", 0)
            with open(generated_path, "r", encoding="utf-8") as stream:
                records = (record_from_json(line) for line in stream if line.strip())
                tuple(
                    WorkloadConstructor().iter_construct(
                        records,
                        unit_kind=WorkloadUnitKind(route.unit_kind),
                    )
                )
            with open(generated_path, "r", encoding="utf-8") as stream:
                return PreparedDatasetStore.publish(
                    target,
                    records=(record_from_json(line) for line in stream if line.strip()),
                    journal=journal,
                )
        finally:
            os.unlink(generated_path)

    def prepare_text_token_random(
        self,
        route: ResolvedTextTokenRandomRoute,
        *,
        tokenizer: object,
        destination: str | os.PathLike[str] | None = None,
    ) -> PreparedDatasetRef:
        self._require_independent(route.unit_kind)
        source_destination = self.work_dir / "normalized-source"
        source_ref = self.prepare_source(
            route.source_locator,
            route,
            destination=source_destination,
        )
        try:
            source_records = tuple(PreparedDatasetStore.open_records(source_ref))
            generated = tuple(generate_text_token_records(route, source_records, tokenizer))
            journal = PreparationJournal()
            journal.diagnostic("route", route.kind.value)
            journal.record_count("source_canonical", len(source_records))
            journal.record_count("generated", len(generated))
            journal.record_count("canonical", len(generated))
            journal.record_count("rejected", 0)
            tuple(
                WorkloadConstructor().iter_construct(
                    generated,
                    unit_kind=WorkloadUnitKind(route.unit_kind),
                )
            )
            target = Path(destination).resolve() if destination else self.work_dir / "prepared"
            return PreparedDatasetStore.publish(target, records=generated, journal=journal)
        finally:
            if source_destination.exists():
                import shutil

                shutil.rmtree(source_destination)

    def prepare_empirical_random(
        self,
        route,
        *,
        tokenizer: object,
        destination: str | os.PathLike[str] | None = None,
    ) -> PreparedDatasetRef:
        self._require_independent(route.unit_kind)
        source_destination = self.work_dir / "empirical-source"
        source_ref = self.prepare_source(
            route.source_locator,
            route,
            destination=source_destination,
        )
        try:
            source_records = tuple(PreparedDatasetStore.open_records(source_ref))
            model = EmpiricalWorkloadModel.build(
                source_records,
                input_kind=route.input_kind,
                unit_kind=WorkloadUnitKind(route.unit_kind),
                sample_limit=route.generation.sample_limit,
                max_turns=route.generation.max_turns,
            )
            generated = tuple(
                model.generate(
                    count=route.generation.count,
                    seed=route.generation.seed,
                    tokenizer=tokenizer,
                )
            )
            tuple(
                WorkloadConstructor().iter_construct(
                    generated,
                    unit_kind=WorkloadUnitKind(route.unit_kind),
                )
            )
            journal = PreparationJournal()
            journal.diagnostic("route", route.kind.value)
            journal.diagnostic("model_version", model.version)
            journal.record_count("source_canonical", len(source_records))
            journal.record_count("generated", len(generated))
            journal.record_count("canonical", len(generated))
            journal.record_count("rejected", 0)
            target = Path(destination).resolve() if destination else self.work_dir / "prepared"
            return PreparedDatasetStore.publish(target, records=generated, journal=journal)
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
        connection: sqlite3.Connection,
        journal: PreparationJournal,
    ) -> Iterator[CanonicalWorkloadRecord]:
        for physical_batch in loader.load(source):
            journal.increment("loaded", len(physical_batch.records))
            normalized = normalizer.normalize(physical_batch)
            for rejection in normalized.rejections:
                journal.reject(rejection)
                journal.increment("rejected")
            for record in normalized.records:
                try:
                    connection.execute(
                        "INSERT INTO identities(source_request_id) VALUES (?)",
                        (record.source_request_id,),
                    )
                except sqlite3.IntegrityError as error:
                    raise ValueError(
                        f"duplicate source request identity: {record.source_request_id!r}"
                    ) from error
                journal.increment("canonical")
                yield record
        journal.counts.setdefault("loaded", 0)
        journal.counts.setdefault("canonical", 0)
        journal.counts.setdefault("rejected", 0)

    def _identity_database(self) -> Path:
        descriptor, name = tempfile.mkstemp(prefix="canonical-identities-", suffix=".sqlite3", dir=self.work_dir)
        os.close(descriptor)
        return Path(name)

    @staticmethod
    def _require_independent(unit_kind: str) -> None:
        if unit_kind != WorkloadUnitKind.INDEPENDENT.value:
            raise ValueError(
                "candidate Prepared Dataset v2 supports independent workloads only"
            )


__all__ = ["DatasetPreparer"]
