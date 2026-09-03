from __future__ import annotations

from dataclasses import dataclass
from typing import TypeAlias


# (event index, raw receive timestamp in ns, output characters).
# Exact tuples of integers can be untracked by GC; tuple subclasses cannot.
OutputEventSample: TypeAlias = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class ResponseTrace:
    turn_id: str
    samples: tuple[OutputEventSample, ...]
    attempt: int = 1


__all__ = ["OutputEventSample", "ResponseTrace"]
