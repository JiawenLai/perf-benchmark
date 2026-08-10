# Immutable, persistence-neutral Run Provenance facts.

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from perf_benchmark.core.plugins import copy_value


def canonical_hash(value: Mapping[str, Any]) -> str:
    payload = json.dumps(
        copy_value(value, frozen=False),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()
