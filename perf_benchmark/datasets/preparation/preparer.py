from __future__ import annotations

import os
import sqlite3
import tempfile
from collections.abc import Iterator
from pathlib import Path

from perf_benchmark.datasets.preparation import (
    CanonicalRecordStore,
    CanonicalWorkloadRecord,
    PreparationJournal,
    PreparedDatasetRef,
)
from perf_benchmark.datasets.preparation.loaders import LoaderDefinition
from perf_benchmark.datasets.preparation.profiles import ProfileDefinition
from perf_benchmark.datasets.preparation.routes import ResolvedSourceRoute


class DatasetPreparer:
    """Execute resolved flat preparation routes and atomically publish canonical data."""

    def __init__(self, work_dir: str | os.PathLike[str]) -> None:
        self.work_dir = Path(work_dir).resolve()

    def prepare_source(
        self,
        source: str | os.PathLike[str],
        route: ResolvedSourceRoute,
        *,
        destination: str | os.PathLike[str] | None = None,
    ) -> PreparedDatasetRef:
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
            return CanonicalRecordStore.publish(target, records=records, journal=journal)
        finally:
            connection.close()
            identity_path.unlink(missing_ok=True)
            for instance in (normalizer, loader):
                close = getattr(instance, "close", None)
                if callable(close):
                    close()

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


__all__ = ["DatasetPreparer"]
