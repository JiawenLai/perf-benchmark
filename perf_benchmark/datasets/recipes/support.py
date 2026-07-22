"""Small validation and conversion helpers for recipe modules."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def text(row: Mapping[str, Any], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"missing {field}")
    return value


def optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def mapping(value: object, *, field: str) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as error:
            raise ValueError(f"{field} must contain valid JSON") from error
        if isinstance(parsed, Mapping):
            return parsed
    raise ValueError(f"{field} must be an object or encoded object")


def integer(value: object) -> int | None:
    return None if value is None else int(value)


def stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()[:24]


def turn_text(value: object) -> str:
    if not isinstance(value, Mapping):
        raise ValueError("conversation turn must be an object")
    value = value.get("value", value.get("content"))
    if not isinstance(value, str) or not value:
        raise ValueError("conversation turn is missing text")
    return value


def boxed_prompt(value: str) -> str:
    return f"{value}\nPlease reason step by step, and put your final answer within \\boxed{{}}."
