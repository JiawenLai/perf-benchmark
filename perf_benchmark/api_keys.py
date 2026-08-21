"""Runtime-only API-key loading and deterministic Logical Request selection."""

from __future__ import annotations

import hashlib
import math
import os
import re
from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_API_KEY_ENVIRONMENT = frozenset({"PERF_TARGET_API_KEY", "PERF_TARGET_API_KEYS"})


class ApiKeySelector(Protocol):
    def select(self, logical_request_ordinal: int, logical_request_id: str) -> tuple[str, int]: ...


def load_api_keys(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    values = os.environ if environ is None else environ
    single = values.get("PERF_TARGET_API_KEY")
    pool = values.get("PERF_TARGET_API_KEYS")
    if single is not None and pool is not None:
        raise ValueError("PERF_TARGET_API_KEY and PERF_TARGET_API_KEYS are mutually exclusive")
    keys = (single.strip(),) if single is not None else (
        tuple(item.strip() for item in pool.split(",")) if pool is not None else ()
    )
    if any(not key for key in keys):
        raise ValueError("API key configuration contains an empty key")
    if any(_CONTROL.search(key) for key in keys):
        raise ValueError("API key configuration contains a control character")
    if len(set(keys)) != len(keys):
        raise ValueError("API key configuration contains duplicate keys")
    return keys


def validate_runtime_environment(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise ValueError("runtime environment must be a JSON object")
    result = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise ValueError("runtime environment keys and values must be strings")
        if key not in _API_KEY_ENVIRONMENT:
            raise ValueError(f"unsupported runtime environment variable: {key!r}")
        result[key] = item
    return result


def worker_environment(overrides: Mapping[str, str]) -> dict[str, str]:
    environment = dict(os.environ)
    environment.pop("PERF_TARGET_API_KEY", None)
    environment.pop("PERF_TARGET_API_KEYS", None)
    environment.update(overrides)
    return environment


def merge_runtime_environment(
    defaults: Mapping[str, str], overrides: object = None
) -> dict[str, str]:
    result = {**validate_runtime_environment(defaults), **validate_runtime_environment(overrides or {})}
    if result:
        load_api_keys(result)
    return result


@dataclass(frozen=True, slots=True)
class RoundRobinApiKeySelector:
    keys: tuple[str, ...]

    def __post_init__(self) -> None:
        keys = tuple(self.keys)
        if not keys or len(set(keys)) != len(keys):
            raise ValueError("API key selector keys must be non-empty and unique")
        object.__setattr__(self, "keys", keys)

    def select(self, logical_request_ordinal: int, _logical_request_id: str) -> tuple[str, int]:
        if logical_request_ordinal < 0:
            raise ValueError("logical request ordinal must not be negative")
        slot = logical_request_ordinal % len(self.keys)
        return self.keys[slot], slot


@dataclass(frozen=True, slots=True)
class WeightedRandomApiKeySelector:
    keys: tuple[str, ...]
    weights: tuple[int | float, ...]
    global_seed: int
    _cumulative: tuple[float, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        keys = tuple(self.keys)
        weights = tuple(float(weight) for weight in self.weights)
        if not keys or len(set(keys)) != len(keys):
            raise ValueError("API key selector keys must be non-empty and unique")
        if len(keys) != len(weights):
            raise ValueError("api_key_weights must contain the same number of items as API keys")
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
        object.__setattr__(self, "_cumulative", tuple(cumulative))

    def select(self, logical_request_ordinal: int, logical_request_id: str) -> tuple[str, int]:
        if logical_request_ordinal < 0 or not logical_request_id:
            raise ValueError("logical request identity must be valid")
        material = f"{self.global_seed}\0{logical_request_ordinal}\0{logical_request_id}".encode()
        fraction = int.from_bytes(hashlib.blake2b(material, digest_size=16).digest(), "big") / (1 << 128)
        total = self._cumulative[-1]
        slot = bisect_right(self._cumulative, min(fraction * total, math.nextafter(total, 0.0)))
        return self.keys[slot], slot


def build_api_key_selector(
    keys: tuple[str, ...], protocol_config: object, *, global_seed: int
) -> ApiKeySelector | None:
    keys = tuple(keys)
    strategy = getattr(protocol_config, "api_key_strategy", "round-robin")
    weights = getattr(protocol_config, "api_key_weights", None)
    if not keys:
        if strategy != "round-robin" or weights is not None:
            raise ValueError("configured API key selection requires API keys")
        return None
    if strategy == "round-robin":
        if weights is not None:
            raise ValueError("api_key_weights may be configured only for random selection")
        return RoundRobinApiKeySelector(keys)
    if strategy != "random":
        raise ValueError(f"unsupported API key selection strategy: {strategy!r}")
    return WeightedRandomApiKeySelector(keys, tuple(1.0 for _ in keys) if weights is None else tuple(weights), global_seed)


def runtime_api_key_context(protocol_config: object, global_seed: int) -> tuple[str, tuple[str, ...], ApiKeySelector | None]:
    keys = load_api_keys()
    return next(iter(keys), str()), keys, build_api_key_selector(
        keys, protocol_config, global_seed=global_seed
    )


__all__ = [
    "ApiKeySelector", "RoundRobinApiKeySelector", "WeightedRandomApiKeySelector",
    "build_api_key_selector", "load_api_keys", "runtime_api_key_context",
    "merge_runtime_environment", "validate_runtime_environment", "worker_environment",
]
