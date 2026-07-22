"""Contracts shared by mapped dataset recipes."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class MappedRecord:
    prompt: str
    answer: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    source_request_id: str | None = None


@dataclass(frozen=True, slots=True)
class MappedDatasetSpec:
    name: str
    map_record: Callable[[Mapping[str, Any]], MappedRecord]
