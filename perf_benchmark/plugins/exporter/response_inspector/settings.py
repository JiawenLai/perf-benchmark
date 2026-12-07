"""Frozen settings for the independent DeepSeek-compatible inspector."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, fields
from typing import Any
from urllib.parse import urlsplit

from perf_benchmark.core.launch_environment import credential


INSPECTOR_VERSION = "response-inspector-v2"


@dataclass(frozen=True, slots=True)
class InspectorSettings:
    url: str
    modelid: str
    apikey: str = field(repr=False)
    confidence: float = 0.8
    delete_after_inspection: bool = False
    concurrency: int = 1
    timeout_seconds: float = 30.0
    drain_timeout_seconds: float = 30.0
    max_tokens: int = 256
    max_retries: int = 1

    def inspection_config(self) -> dict:
        identity = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "apikey"}
        identity["inspector_version"] = INSPECTOR_VERSION
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        return {
            "config_id": hashlib.sha256(encoded).hexdigest(),
            "modelid": self.modelid,
            "confidence": self.confidence,
            "inspector_version": INSPECTOR_VERSION,
        }


def parse_settings(settings: dict[str, Any]) -> InspectorSettings:
    unknown = set(settings) - {field.name for field in fields(InspectorSettings)}
    if unknown:
        raise ValueError("unknown response-inspector settings: " + ", ".join(sorted(unknown)))
    values = dict(settings)
    for name in ("url", "modelid", "apikey"):
        value = values.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"response-inspector.{name} must be a nonempty string")
        values[name] = value.strip()
    try:
        url = urlsplit(values["url"])
        valid = (url.scheme in {"http", "https"} and url.hostname and url.username is None
                 and url.password is None and not url.query and not url.fragment and not any(
                     c.isspace() or ord(c) < 32 for c in values["url"]))
        _ = url.port
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("response-inspector.url must be an HTTP(S) URL without credentials, query or fragment")
    key = values["apikey"]
    if key.startswith("${"):
        match = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", key)
        if not match:
            raise ValueError("invalid environment reference in response-inspector.apikey")
    else:
        _validate_bearer(key)
    values["apikey"] = key
    for name, minimum, maximum in (
        ("confidence", 0, 1), ("timeout_seconds", 0, 3600), ("drain_timeout_seconds", 0, 86400),
        ("max_tokens", 1, 65536), ("concurrency", 1, 128), ("max_retries", 0, 3),
    ):
        if name not in values:
            continue
        value = values[name]
        integral = name in {"max_tokens", "concurrency", "max_retries"}
        if (type(value) not in ((int,) if integral else (int, float))
                or not minimum <= value <= maximum or name == "timeout_seconds" and value == 0):
            raise ValueError(f"invalid response-inspector.{name}")
        if not integral:
            values[name] = float(value)
    if type(values.get("delete_after_inspection", False)) is not bool:
        raise ValueError("response-inspector.delete_after_inspection must be boolean")
    return InspectorSettings(**values)


def _validate_bearer(key: str) -> None:
    if not key.isascii() or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key):
        raise ValueError("response-inspector.apikey must be a valid bearer credential")


def resolve_api_key(settings: InspectorSettings) -> str:
    key = settings.apikey
    if key.startswith("${"):
        variable = key[2:-1]
        key = credential(variable) or ""
        if not key.strip():
            raise ValueError(f"missing response-inspector.apikey environment variable {variable}")
        _validate_bearer(key)
    return key
