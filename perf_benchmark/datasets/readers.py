from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import ijson


class DatasetReadError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RawRecord:
    value: object
    source_ref: str


class JsonlReader:
    name = "jsonl"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as error:
                    raise DatasetReadError(
                        f"failed to decode {path} line {line_number}: {error.msg}"
                    ) from error
                yield RawRecord(value=value, source_ref=f"{path}:{line_number}")


class JsonArrayReader:
    name = "json-array"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("rb") as stream:
            try:
                for index, value in enumerate(ijson.items(stream, "item")):
                    yield RawRecord(value=value, source_ref=f"{path}:$[{index}]")
            except (ijson.JSONError, ValueError) as error:
                raise DatasetReadError(f"failed to decode {path}: {error}") from error

