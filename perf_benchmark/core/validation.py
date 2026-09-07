"""Shared numeric validation for frozen facts and plugin configuration."""

import math
from typing import Literal, overload


def random_seed(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("seed must be an integer")
    return value


@overload
def positive_int(value: object, name: str, *, optional: Literal[False] = False) -> int: ...
@overload
def positive_int(value: object, name: str, *, optional: Literal[True]) -> int | None: ...
def positive_int(value, name, *, optional=False):
    if optional and value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def positive_number(value, name, *, optional=False, allow_zero=False):
    if optional and value is None:
        return None
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0 or (not allow_zero and value == 0)):
        bound = "nonnegative" if allow_zero else "positive"
        raise ValueError(f"{name} must be finite and {bound}")
    return float(value)
