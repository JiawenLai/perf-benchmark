"""Canonical bounded distributions used by benchmark stochastic policies."""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from statistics import NormalDist
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationInfo,
    model_validator,
)


DistributionName = Literal[
    "constant",
    "uniform",
    "normal",
    "lognormal",
    "exponential",
    "poisson",
    "zipf",
    "weighted",
    "mixture",
]
Numeric = StrictInt | StrictFloat
Scalar = Numeric | StrictStr


class DistributionValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: Scalar
    weight: Annotated[StrictFloat | StrictInt, Field(gt=0)]


class DistributionConfig(BaseModel):
    """The single public distribution shape.

    Values remain scalar at the model boundary so the same contract can be used
    for integer counts and explicitly-unit-bearing durations. Domain wrappers
    below validate and normalize those scalars for their consumers.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    distribution: DistributionName
    value: Scalar | None = None
    min: Scalar | None = None
    max: Scalar | None = None
    mean: Scalar | None = None
    stddev: Scalar | None = None
    rate: Scalar | None = None
    alpha: Annotated[StrictFloat | StrictInt, Field(gt=0)] | None = None
    values: tuple[DistributionValue, ...] | None = None
    components: tuple["DistributionComponent", ...] | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> "DistributionConfig":
        parameters = {
            name: getattr(self, name)
            for name in ("value", "min", "max", "mean", "stddev", "rate", "alpha", "values", "components")
            if getattr(self, name) is not None
        }
        kind = self.distribution
        required: frozenset[str]
        if kind == "constant":
            required = frozenset(("value",))
        elif kind in {"uniform", "normal", "lognormal", "exponential", "poisson", "zipf", "mixture"}:
            required = frozenset(("min", "max"))
        else:
            required = frozenset(("min", "max", "values"))
        missing = required - parameters.keys()
        if missing:
            raise ValueError(f"{kind} distribution requires {', '.join(sorted(missing))}")

        allowed = {
            "constant": {"value"},
            "uniform": {"min", "max"},
            "normal": {"min", "max", "mean", "stddev"},
            "lognormal": {"min", "max", "mean", "stddev"},
            "exponential": {"min", "max", "mean"},
            "poisson": {"min", "max", "rate"},
            "zipf": {"min", "max", "alpha"},
            "weighted": {"min", "max", "values"},
            "mixture": {"min", "max", "components"},
        }[kind]
        unexpected = parameters.keys() - allowed
        if unexpected:
            raise ValueError(f"{kind} distribution does not accept {', '.join(sorted(unexpected))}")
        for name in ("value", "min", "max", "mean", "stddev", "rate"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str) and not math.isfinite(float(value)):
                raise ValueError(f"distribution {name} must be finite")
        if kind in {"normal", "lognormal"}:
            if self.mean is None or self.stddev is None:
                raise ValueError(f"{kind} distribution requires positive mean and stddev")
            if not isinstance(self.mean, str) and (
                float(self.mean) <= 0 or float(self.stddev) <= 0
            ):
                raise ValueError(f"{kind} distribution requires positive mean and stddev")
        if kind == "exponential" and self.mean is None:
            raise ValueError("exponential distribution requires positive mean")
        if kind == "exponential" and not isinstance(self.mean, str) and float(self.mean) <= 0:
            raise ValueError("exponential distribution requires positive mean")
        if kind == "poisson" and self.rate is None:
            raise ValueError("poisson distribution requires positive rate")
        if kind == "poisson" and not isinstance(self.rate, str) and float(self.rate) <= 0:
            raise ValueError("poisson distribution requires positive rate")
        if kind == "zipf" and self.alpha is None:
            raise ValueError("zipf distribution requires alpha")
        if self.min is not None and self.max is not None:
            if isinstance(self.min, str) != isinstance(self.max, str):
                raise ValueError("distribution bounds must use the same value type")
            if not isinstance(self.min, str) and self.min > self.max:
                raise ValueError("distribution max must not be below min")
        if self.values is not None:
            if not self.values:
                raise ValueError("weighted distribution values must not be empty")
            if self.min is not None and self.max is not None and not isinstance(self.min, str):
                if any(item.value < self.min or item.value > self.max for item in self.values):
                    raise ValueError("weighted values must fall within min and max")
        if kind == "mixture":
            if not self.components:
                raise ValueError("mixture distribution components must not be empty")
            if self.min is not None and self.max is not None and not isinstance(self.min, str):
                for component in self.components:
                    nested = component.distribution
                    nested_min = nested.value if nested.distribution == "constant" else nested.min
                    nested_max = nested.value if nested.distribution == "constant" else nested.max
                    if nested_min is not None and (
                        nested_min < self.min or nested_max > self.max
                    ):
                        raise ValueError("mixture components must fall within min and max")
        return self


class DistributionComponent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    weight: Annotated[StrictFloat | StrictInt, Field(gt=0)]
    distribution: DistributionConfig


DistributionConfig.model_rebuild()


class IntegerDistributionConfig(DistributionConfig):
    """Distribution contract for count-like values."""

    @model_validator(mode="after")
    def reject_duration_values(self) -> "IntegerDistributionConfig":
        for name in ("value", "min", "max", "mean", "stddev", "rate"):
            if isinstance(getattr(self, name), str):
                raise ValueError(f"integer distribution {name} must be numeric")
        if self.values and any(isinstance(item.value, str) for item in self.values):
            raise ValueError("integer distribution weighted values must be numeric")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("distribution max must not be below min")
        if self.distribution in {"poisson", "zipf"} and self.min is not None:
            if not float(self.min).is_integer() or not float(self.max).is_integer():
                raise ValueError(f"{self.distribution} distribution bounds must be integers")
        support = (
            (self.value, self.value)
            if self.distribution == "constant"
            else (self.min, self.max)
        )
        if support[0] is not None and _half_up(float(support[0])) < 1:
            raise ValueError("integer distribution values must round to at least 1")
        if self.values and any(_half_up(float(item.value)) < 1 for item in self.values):
            raise ValueError("integer distribution weighted values must round to at least 1")
        return self


_DURATION_RE = re.compile(r"^(?P<number>(?:0|[1-9]\d*)(?:\.\d+)?)?(?P<unit>ns|us|ms|s|m)$")
_DURATION_SCALE = {"ns": Decimal(1), "us": Decimal(1_000), "ms": Decimal(1_000_000), "s": Decimal(1_000_000_000), "m": Decimal(60_000_000_000)}


def duration_ns(value: str, field: str = "duration") -> int:
    match = _DURATION_RE.fullmatch(value)
    if match is None or match.group("number") is None:
        raise ValueError(f"{field} must be a duration with ns, us, ms, s, or m units")
    try:
        result = Decimal(match.group("number")) * _DURATION_SCALE[match.group("unit")]
    except (InvalidOperation, KeyError) as error:
        raise ValueError(f"{field} must be a finite duration") from error
    if result <= 0 or result != result.to_integral_value():
        raise ValueError(f"{field} must resolve to a positive whole nanosecond")
    return int(result)


class DurationDistributionConfig(DistributionConfig):
    """Distribution contract for duration values, normalized to nanoseconds."""

    @model_validator(mode="after")
    def normalize_durations(self, info: ValidationInfo) -> "DurationDistributionConfig":
        normalized = bool(info.context and info.context.get("normalized_duration_ns"))
        for name in ("value", "min", "max", "mean", "stddev"):
            value = getattr(self, name)
            if value is not None:
                if normalized and isinstance(value, int) and value > 0:
                    continue
                if not isinstance(value, str):
                    raise ValueError(f"duration distribution {name} must include an explicit unit")
                object.__setattr__(self, name, duration_ns(value, f"distribution.{name}"))
        if self.rate is not None:
            if normalized and isinstance(self.rate, int) and self.rate > 0:
                pass
            elif not isinstance(self.rate, str):
                raise ValueError("duration distribution rate must include an explicit unit")
            else:
                object.__setattr__(self, "rate", duration_ns(self.rate, "distribution.rate"))
        if self.values:
            object.__setattr__(
                self,
                "values",
                tuple(
                    DistributionValue(
                        value=(
                            item.value
                            if normalized and isinstance(item.value, int) and item.value > 0
                            else duration_ns(item.value, "distribution.values.value")
                        ),
                        weight=item.weight,
                    )
                    for item in self.values
                ),
            )
        if self.components:
            object.__setattr__(
                self,
                "components",
                tuple(
                    DistributionComponent(
                        weight=component.weight,
                        distribution=DurationDistributionConfig.model_validate(
                            component.distribution.model_dump(), context=info.context
                        ),
                    )
                    for component in self.components
                ),
            )
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("distribution max must not be below min")
        if self.values and any(item.value < self.min or item.value > self.max for item in self.values):
            raise ValueError("weighted values must fall within min and max")
        if self.components:
            for component in self.components:
                nested = component.distribution
                nested_min = nested.value if nested.distribution == "constant" else nested.min
                nested_max = nested.value if nested.distribution == "constant" else nested.max
                if nested_min is not None and (
                    nested_min < self.min or nested_max > self.max
                ):
                    raise ValueError("mixture components must fall within min and max")
        return self


def _half_up(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True, slots=True)
class BoundedDistribution:
    config: DistributionConfig

    def sample(self, rng: random.Random, *, minimum: int | float = 1) -> int | float:
        raw = self._sample_raw(rng)
        if isinstance(self.config, DurationDistributionConfig) and isinstance(raw, int):
            if raw < minimum:
                raise ValueError(f"sampled duration value {raw} is below minimum {minimum}")
            return raw
        if isinstance(self.config, IntegerDistributionConfig):
            value = _half_up(float(raw))
            low = _half_up(float(self.config.min)) if self.config.min is not None else value
            high = _half_up(float(self.config.max)) if self.config.max is not None else value
            if value < minimum or value < low or value > high:
                raise ValueError(f"sampled integer distribution value {value} is below minimum {minimum}")
            return value
        return _half_up(float(raw))

    def _sample_raw(self, rng: random.Random) -> float | int:
        config = self.config
        kind = config.distribution
        if kind == "constant":
            return _number(config.value)
        low, high = _number(config.min), _number(config.max)
        if kind == "uniform":
            if low.is_integer() and high.is_integer():
                return rng.randint(int(low), int(high))
            return rng.uniform(low, high)
        if kind == "normal":
            return _truncated_normal(rng, _number(config.mean), _number(config.stddev), low, high)
        if kind == "lognormal":
            mean, stddev = _number(config.mean), _number(config.stddev)
            sigma2 = math.log1p((stddev / mean) ** 2)
            return math.exp(_truncated_normal(rng, math.log(mean) - sigma2 / 2, math.sqrt(sigma2), math.log(low), math.log(high)))
        if kind == "exponential":
            mean = _number(config.mean)
            lower_survival, upper_survival = math.exp(-low / mean), math.exp(-high / mean)
            return -mean * math.log(rng.uniform(upper_survival, lower_survival))
        if kind == "poisson":
            return _truncated_poisson(rng, _number(config.rate), int(low), int(high))
        if kind == "zipf":
            if high - low > 100_000:
                raise ValueError("zipf range is too wide")
            values = tuple(range(int(low), int(high) + 1))
            weights = tuple(value ** (-float(config.alpha)) for value in values)
            return rng.choices(values, weights=weights, k=1)[0]
        if kind == "weighted":
            values = tuple(_number(item.value) for item in config.values or ())
            return rng.choices(values, weights=tuple(item.weight for item in config.values or ()), k=1)[0]
        components = config.components or ()
        choice = rng.choices(components, weights=tuple(item.weight for item in components), k=1)[0]
        return BoundedDistribution(_as_domain(choice.distribution, self.config))._sample_raw(rng)


def _as_domain(config: DistributionConfig, parent: DistributionConfig) -> DistributionConfig:
    if isinstance(parent, IntegerDistributionConfig):
        return (
            config
            if isinstance(config, IntegerDistributionConfig)
            else IntegerDistributionConfig.model_validate(config.model_dump())
        )
    return (
        config
        if isinstance(config, DurationDistributionConfig)
        else DurationDistributionConfig.model_validate(config.model_dump())
    )


def _number(value: Scalar | None) -> float:
    if value is None:
        raise ValueError("distribution parameter is required")
    return float(value)


def _truncated_normal(rng: random.Random, mean: float, stddev: float, low: float, high: float) -> float:
    distribution = NormalDist(mean, stddev)
    lower, upper = distribution.cdf(low), distribution.cdf(high)
    if not lower < upper:
        raise ValueError("normal distribution bounds have no probability mass")
    probability = lower + (upper - lower) * rng.random()
    probability = min(math.nextafter(upper, lower), max(math.nextafter(lower, upper), probability))
    return distribution.inv_cdf(probability)


def _truncated_poisson(rng: random.Random, rate: float, low: int, high: int) -> int:
    if low < 0:
        raise ValueError("poisson bounds must be non-negative")
    log_weights = [
        value * math.log(rate) - math.lgamma(value + 1)
        for value in range(low, high + 1)
    ]
    maximum = max(log_weights)
    weights = [math.exp(value - maximum) for value in log_weights]
    return rng.choices(tuple(range(low, high + 1)), weights=weights, k=1)[0]


def compile_distribution(config: DistributionConfig, *, integer: bool = False) -> BoundedDistribution:
    if integer:
        normalized = (
            config
            if isinstance(config, IntegerDistributionConfig)
            else IntegerDistributionConfig.model_validate(config.model_dump())
        )
    else:
        normalized = (
            config
            if isinstance(config, DurationDistributionConfig)
            else DurationDistributionConfig.model_validate(config.model_dump())
        )
    return BoundedDistribution(normalized)


__all__ = [
    "BoundedDistribution",
    "DistributionComponent",
    "DistributionConfig",
    "DistributionName",
    "DistributionValue",
    "DurationDistributionConfig",
    "IntegerDistributionConfig",
    "compile_distribution",
    "duration_ns",
]
