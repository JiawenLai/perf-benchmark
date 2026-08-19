"""Run-frozen API key selection for protocol requests."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def load_api_keys(environ: dict[str, str] | None = None) -> tuple[str, ...]:
    """Parse the mutually exclusive runtime API key environment variables."""
    env = os.environ if environ is None else environ
    single = env.get("PERF_TARGET_API_KEY")
    multiple = env.get("PERF_TARGET_API_KEYS")
    if single is not None and multiple is not None:
        raise ValueError("PERF_TARGET_API_KEY and PERF_TARGET_API_KEYS are mutually exclusive")
    if single is not None:
        values = (single.strip(),)
    elif multiple is not None:
        values = tuple(item.strip() for item in multiple.split(","))
    else:
        return ()
    if any(not item for item in values):
        raise ValueError("API key configuration contains an empty key")
    if any(_CONTROL.search(item) for item in values):
        raise ValueError("API key configuration contains a control character")
    if len(set(values)) != len(values):
        raise ValueError("API key configuration contains duplicate keys")
    return values


@dataclass(slots=True)
class RoundRobinApiKeySelector:
    keys: tuple[str, ...]
    _next: int = field(default=0, init=False)
    _assigned: dict[str, str] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self.keys = tuple(self.keys)
        if len(set(self.keys)) != len(self.keys):
            raise ValueError("API key selector keys must be unique")

    def select(self, logical_request_id: str) -> str:
        """Select once per Logical Request; retries reuse the assigned key."""
        if not self.keys:
            return ""
        existing = self._assigned.get(logical_request_id)
        if existing is not None:
            return existing
        value = self.keys[self._next % len(self.keys)]
        self._next += 1
        self._assigned[logical_request_id] = value
        return value

