from __future__ import annotations

import math
import random
from dataclasses import dataclass
from collections.abc import Callable, Mapping


@dataclass(frozen=True, slots=True)
class IntegerDistribution:
    kind: str
    minimum: int
    maximum: int
    sampler: Callable[[random.Random], int]

    def sample(self, rng: random.Random) -> int:
        return min(self.maximum, max(self.minimum, int(self.sampler(rng))))


def integer_distribution(
    config: object,
    field: str,
    *,
    depth: int = 0,
    minimum_allowed: int = 1,
) -> IntegerDistribution:
    if not isinstance(config, Mapping):
        raise ValueError(f"{field} must be an object")
    if depth > 4:
        raise ValueError(f"{field} mixture nesting is too deep")
    kind = config.get("distribution", "uniform")
    if kind == "constant":
        value = _integer(config, "value", minimum=minimum_allowed, field=field)
        return IntegerDistribution(kind, value, value, lambda _rng: value)
    if kind == "uniform":
        low, high = _bounds(config, field, minimum_allowed)
        return IntegerDistribution(kind, low, high, lambda rng: rng.randint(low, high))
    if kind in {"custom", "empirical"}:
        return _weighted(config, field, kind, minimum_allowed)
    if kind == "normal":
        low, high = _bounds(config, field, minimum_allowed)
        mean = _number(config, "mean", field=field)
        stddev = _number(config, "stddev", field=field, positive=True)
        return IntegerDistribution(kind, low, high, lambda rng: round(rng.gauss(mean, stddev)))
    if kind == "lognormal":
        low, high = _bounds(config, field, minimum_allowed)
        mean = _number(config, "mean", field=field)
        sigma = _number(config, "sigma", field=field, positive=True)
        return IntegerDistribution(kind, low, high, lambda rng: round(rng.lognormvariate(mean, sigma)))
    if kind == "poisson":
        low, high = _bounds(config, field, minimum_allowed)
        rate = _number(config, "lambda", field=field, positive=True)
        return IntegerDistribution(kind, low, high, lambda rng: _poisson(rng, rate))
    if kind == "zipf":
        low, high = _bounds(config, field, minimum_allowed)
        if high - low > 100_000:
            raise ValueError(f"{field} zipf range is too wide")
        alpha = _number(config, "alpha", field=field, positive=True)
        values = tuple(range(low, high + 1))
        weights = tuple(1.0 / (index**alpha) for index in range(1, len(values) + 1))
        return IntegerDistribution(
            kind, low, high, lambda rng: rng.choices(values, weights=weights, k=1)[0]
        )
    if kind == "mixture":
        components = config.get("components")
        if not isinstance(components, list) or not components:
            raise ValueError(f"{field}.components must be a non-empty list")
        parsed, weights = [], []
        for index, item in enumerate(components):
            if not isinstance(item, Mapping):
                raise ValueError(f"{field}.components items must be objects")
            weights.append(_number(item, "weight", field=f"{field}.components[{index}]", positive=True))
            component = item.get("value")
            if "distribution" in item:
                component = {key: value for key, value in item.items() if key != "weight"}
            elif not isinstance(component, Mapping):
                raise ValueError(
                    f"{field}.components[{index}] must contain a distribution object"
                )
            parsed.append(
                integer_distribution(
                    component,
                    f"{field}.components[{index}]",
                    depth=depth + 1,
                    minimum_allowed=minimum_allowed,
                )
            )
        return IntegerDistribution(
            kind,
            min(item.minimum for item in parsed),
            max(item.maximum for item in parsed),
            lambda rng: rng.choices(parsed, weights=weights, k=1)[0].sample(rng),
        )
    raise ValueError(f"unsupported {field} distribution: {kind!r}")


def _weighted(
    config: Mapping,
    field: str,
    kind: str,
    minimum_allowed: int,
) -> IntegerDistribution:
    items = config.get("values")
    if not isinstance(items, list) or not items:
        raise ValueError(f"{field}.values must be a non-empty list")
    values, weights = [], []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError(f"{field}.values items must be objects")
        item_field = f"{field}.values[{len(values)}]"
        values.append(_integer(item, "value", minimum=minimum_allowed, field=item_field))
        weights.append(_number(item, "weight", field=item_field, positive=True))
    return IntegerDistribution(
        kind,
        min(values),
        max(values),
        lambda rng: rng.choices(values, weights=weights, k=1)[0],
    )


def _bounds(config: Mapping, field: str, minimum_allowed: int) -> tuple[int, int]:
    low = _integer(config, "min", minimum=minimum_allowed, field=field)
    high = _integer(config, "max", minimum=low, field=field)
    if high < low:
        raise ValueError(f"{field}.max must not be below min")
    return low, high


def _integer(config: Mapping, name: str, *, minimum: int, field: str) -> int:
    value = config.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{field}.{name} must be an integer >= {minimum}")
    return value


def _number(config: Mapping, name: str, *, field: str, positive: bool = False) -> float:
    value = config.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field}.{name} must be a finite number")
    if positive and value <= 0:
        raise ValueError(f"{field}.{name} must be positive")
    return float(value)


def _poisson(rng: random.Random, rate: float) -> int:
    if rate > 50:
        return max(0, round(rng.gauss(rate, math.sqrt(rate))))
    limit, product, count = math.exp(-rate), 1.0, 0
    while product > limit:
        count += 1
        product *= rng.random()
    return count - 1
