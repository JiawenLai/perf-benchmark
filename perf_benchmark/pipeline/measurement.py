from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple


class StreamSample(NamedTuple):
    index: int
    received_ns: int
    output_chars: int


@dataclass(frozen=True, slots=True)
class StreamTrace:
    turn_id: str
    samples: tuple[StreamSample, ...]


__all__ = ["StreamSample", "StreamTrace"]
