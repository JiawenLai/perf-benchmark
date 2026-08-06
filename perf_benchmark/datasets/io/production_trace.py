from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from perf_benchmark.datasets.io.readers import DatasetReadError, RawRecord
from perf_benchmark.datasets.batches import raw_json_batch


class ProductionTraceReader:
    name = "production-trace"
    version = "1"

    def __init__(self, max_record_bytes: int) -> None:
        if max_record_bytes <= 0:
            raise ValueError("production trace record bound must be positive")
        self.max_record_bytes = max_record_bytes

    def read_batches(
        self,
        source: str | Path,
        *,
        batch_rows: int,
        batch_bytes: int,
    ):
        path = Path(source)
        source_refs: list[str] = []
        values: list[str] = []
        buffered_bytes = 0
        with path.open("rb") as stream:
            lines = iter(lambda: stream.readline(self.max_record_bytes + 1), b"")
            for line_number, line in enumerate(lines, start=1):
                if len(line) > self.max_record_bytes:
                    raise DatasetReadError(
                        f"{path}:{line_number}: production trace record exceeds "
                        f"max_record_bytes={self.max_record_bytes} before JSON parsing"
                    )
                if not line.strip():
                    continue
                try:
                    text = line.decode("utf-8")
                    json.loads(text)
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise DatasetReadError(
                        f"failed to decode production trace {path} line {line_number}: {error}"
                    ) from error
                if values and (
                    len(values) >= batch_rows
                    or buffered_bytes + len(line) > batch_bytes
                ):
                    yield raw_json_batch(source_refs, values)
                    source_refs, values, buffered_bytes = [], [], 0
                source_refs.append(f"{path}:{line_number}")
                values.append(text)
                buffered_bytes += len(line)
        if values:
            yield raw_json_batch(source_refs, values)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("rb") as stream:
            lines = iter(lambda: stream.readline(self.max_record_bytes + 1), b"")
            for line_number, line in enumerate(lines, start=1):
                if len(line) > self.max_record_bytes:
                    raise DatasetReadError(
                        f"{path}:{line_number}: production trace record exceeds "
                        f"max_record_bytes={self.max_record_bytes} before JSON parsing"
                    )
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise DatasetReadError(
                        f"failed to decode production trace {path} line {line_number}: {error}"
                    ) from error
                yield RawRecord(value, f"{path}:{line_number}")
