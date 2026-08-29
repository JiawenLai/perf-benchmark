from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Mapping

import pyarrow as pa
import pyarrow.parquet as pq

from perf_benchmark.corpus.records import NormalizationRejection


@dataclass(slots=True)
class PreparationLedger:
    counts: dict[str, int] = field(default_factory=dict)
    diagnostics: dict[str, str] = field(default_factory=dict)
    rejections: tuple[NormalizationRejection, ...] = ()
    work_dir: Path | None = field(default=None, repr=False)
    batch_rows: int = field(default=512, repr=False)
    _rejection_path: Path | None = field(default=None, init=False, repr=False)
    _rejection_writer: pq.ParquetWriter | None = field(default=None, init=False, repr=False)
    _rejection_rows: list[dict[str, object]] = field(default_factory=list, init=False, repr=False)
    _rejection_counts: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _rejections_finalized: bool = field(default=False, init=False, repr=False)

    REJECTION_SAMPLE_LIMIT = 100

    def __post_init__(self) -> None:
        if self.batch_rows <= 0:
            raise ValueError("rejection batch size must be positive")
        if self.work_dir is not None:
            self.work_dir = Path(self.work_dir).resolve()
        initial = tuple(self.rejections)
        self.rejections = ()
        for rejection in initial:
            self.reject(rejection)

    def record_count(self, name: str, count: int) -> None:
        if count < 0:
            raise ValueError("preparation counts must not be negative")
        self.counts[name] = count

    def increment(self, name: str, amount: int = 1) -> None:
        if amount < 0:
            raise ValueError("preparation count increments must not be negative")
        self.counts[name] = self.counts.get(name, 0) + amount

    def diagnostic(self, name: str, value: object) -> None:
        self.diagnostics[name] = str(value)

    def reject(self, rejection: NormalizationRejection) -> None:
        if self._rejections_finalized:
            raise RuntimeError("normalization rejection ledger is finalized")
        if self._rejection_writer is None:
            directory = self.work_dir
            if directory is not None:
                directory.mkdir(parents=True, exist_ok=True)
            descriptor, name = tempfile.mkstemp(
                prefix=".preparation-rejections-",
                suffix=".parquet",
                dir=directory,
            )
            os.close(descriptor)
            self._rejection_path = Path(name)
            self._rejection_writer = pq.ParquetWriter(
                self._rejection_path,
                pa.schema(
                    (
                        pa.field("ordinal", pa.int64(), nullable=False),
                        pa.field("source_ref", pa.string(), nullable=False),
                        pa.field("dataset_identity", pa.string(), nullable=False),
                        pa.field("code", pa.string(), nullable=False),
                        pa.field("message", pa.string(), nullable=False),
                    )
                ),
            )
        self._rejection_rows.append(
            {
                "ordinal": sum(self._rejection_counts.values()),
                "source_ref": rejection.source_ref,
                "dataset_identity": rejection.dataset_identity,
                "code": rejection.code,
                "message": rejection.message,
            }
        )
        self._rejection_counts[rejection.code] = self._rejection_counts.get(rejection.code, 0) + 1
        if len(self._rejection_rows) >= self.batch_rows:
            self._flush_rejections()
        if len(self.rejections) < self.REJECTION_SAMPLE_LIMIT:
            self.rejections = (*self.rejections, rejection)

    def iter_rejections(self) -> Iterator[NormalizationRejection]:
        if self._rejection_writer is None:
            if not self._rejections_finalized or self._rejection_path is None:
                yield from self.rejections
                return
            yield from self._read_rejections()
            return
        self._flush_rejections()
        self._rejection_writer.close()
        self._rejection_writer = None
        self._rejections_finalized = True
        yield from self._read_rejections()

    def _read_rejections(self) -> Iterator[NormalizationRejection]:
        assert self._rejection_path is not None
        for batch in pq.ParquetFile(self._rejection_path).iter_batches(batch_size=self.batch_rows):
            for row in batch.to_pylist():
                yield NormalizationRejection(
                    row["source_ref"],
                    row["code"],
                    row["message"],
                    row["dataset_identity"],
                )

    @property
    def rejection_counts(self) -> Mapping[str, int]:
        return dict(self._rejection_counts)

    def _flush_rejections(self) -> None:
        if self._rejection_writer is None or not self._rejection_rows:
            return
        self._rejection_writer.write_table(
            pa.Table.from_pylist(self._rejection_rows, schema=self._rejection_writer.schema)
        )
        self._rejection_rows.clear()

    def close(self) -> None:
        if self._rejection_writer is not None:
            self._flush_rejections()
            self._rejection_writer.close()
            self._rejection_writer = None
        if self._rejection_path is not None:
            self._rejection_path.unlink(missing_ok=True)
            self._rejection_path = None

    @classmethod
    def reopened(
        cls,
        *,
        counts: Mapping[str, int],
        diagnostics: Mapping[str, str],
        rejections: tuple[NormalizationRejection, ...],
        rejection_counts: Mapping[str, int],
    ) -> "PreparationLedger":
        ledger = cls(counts=dict(counts), diagnostics=dict(diagnostics))
        ledger.rejections = tuple(rejections[: cls.REJECTION_SAMPLE_LIMIT])
        ledger._rejection_counts.update(rejection_counts)
        ledger._rejections_finalized = True
        return ledger


__all__ = ["PreparationLedger"]
