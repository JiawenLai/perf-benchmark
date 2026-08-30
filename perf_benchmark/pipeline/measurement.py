from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class MeasurementFact:
    kind: str
    at_ns: int
    run_id: str
    trial_id: str | None = None
    session_id: str | None = None
    turn_id: str | None = None
    data: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))


__all__ = ["MeasurementFact"]
