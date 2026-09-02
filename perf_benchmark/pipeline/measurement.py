from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple


class OutputEventSample(NamedTuple):
    index: int
    received_ns: int
    output_chars: int


@dataclass(frozen=True, slots=True)
class ResponseTrace:
    turn_id: str
    samples: tuple[OutputEventSample, ...]


__all__ = ["OutputEventSample", "ResponseTrace"]
