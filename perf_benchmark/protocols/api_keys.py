"""Run-frozen API-key selection for protocol requests."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Protocol


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class ApiKeySelector(Protocol):
    def select(self, logical_request_id: str, logical_request_ordinal: int) -> str: ...

    def slot(self, logical_request_id: str, logical_request_ordinal: int) -> int: ...


def load_api_keys(environ: dict[str, str] | None = None) -> tuple[str, ...]:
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


@dataclass(frozen=True, slots=True)
class RoundRobinApiKeySelector:
    keys: tuple[str, ...]

    def __post_init__(self) -> None:
        keys = tuple(self.keys)
        if len(set(keys)) != len(keys):
            raise ValueError("API key selector keys must be unique")
        object.__setattr__(self, "keys", keys)

    def slot(self, logical_request_id: str, logical_request_ordinal: int) -> int:
        if not logical_request_id:
            raise ValueError("logical_request_id must not be empty")
        if logical_request_ordinal < 0:
            raise ValueError("logical_request_ordinal must not be negative")
        return logical_request_ordinal % len(self.keys) if self.keys else -1

    def select(self, logical_request_id: str, logical_request_ordinal: int) -> str:
        slot = self.slot(logical_request_id, logical_request_ordinal)
        return "" if slot < 0 else self.keys[slot]


@dataclass(frozen=True, slots=True)
class WeightedRandomApiKeySelector:
    keys: tuple[str, ...]
    weights: tuple[float, ...]
    global_seed: int
    _cumulative_weights: tuple[float, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        keys = tuple(self.keys)
        weights = tuple(float(weight) for weight in self.weights)
        if not keys:
            raise ValueError("random API key selection requires API keys")
        if len(keys) != len(weights):
            raise ValueError("api_key_weights must contain the same number of items as API keys")
        if len(set(keys)) != len(keys):
            raise ValueError("API key selector keys must be unique")
        if any(not math.isfinite(weight) or weight <= 0 for weight in weights):
            raise ValueError("api_key_weights must contain only positive finite numbers")
        cumulative: list[float] = []
        total = 0.0
        for weight in weights:
            total += weight
            cumulative.append(total)
        if not math.isfinite(total):
            raise ValueError("api_key_weights total must be finite")
        object.__setattr__(self, "keys", keys)
        object.__setattr__(self, "weights", weights)
        object.__setattr__(self, "_cumulative_weights", tuple(cumulative))

    def slot(self, logical_request_id: str, logical_request_ordinal: int) -> int:
        material = json.dumps(
            [self.global_seed, "api-key-selection-v2", logical_request_id, logical_request_ordinal],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        digest = hashlib.blake2b(material.encode(), digest_size=16).digest()
        fraction = int.from_bytes(digest, "big") / (1 << 128)
        total = self._cumulative_weights[-1]
        draw = min(fraction * total, math.nextafter(total, 0.0))
        return bisect_right(self._cumulative_weights, draw)

    def select(self, logical_request_id: str, logical_request_ordinal: int) -> str:
        return self.keys[self.slot(logical_request_id, logical_request_ordinal)]


def build_api_key_selector(
    keys: tuple[str, ...], protocol_config: object, *, global_seed: int
) -> ApiKeySelector | None:
    keys = tuple(keys)
    strategy = getattr(protocol_config, "api_key_strategy", "round-robin")
    configured_weights = getattr(protocol_config, "api_key_weights", None)
    if not keys:
        if strategy != "round-robin" or configured_weights is not None:
            raise ValueError("configured API key selection requires API keys")
        return None
    if strategy == "round-robin":
        if configured_weights is not None:
            raise ValueError("api_key_weights may be configured only for random selection")
        return RoundRobinApiKeySelector(keys)
    if strategy != "random":
        raise ValueError(f"unsupported API key selection strategy: {strategy!r}")
    weights = tuple(1.0 for _ in keys) if configured_weights is None else tuple(configured_weights)
    return WeightedRandomApiKeySelector(keys, weights, global_seed)
