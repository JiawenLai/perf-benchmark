"""Read-time ranking from persisted metric values; no timing formulas."""

from functools import lru_cache
import math

import orjson

from .metric_codec import restore_metrics


@lru_cache(maxsize=128)
def _layout(payload):
    return orjson.loads(payload)


def saved_e2e_seconds(stored, layout, base_stored, base_layout):
    """Respect final-Turn patches, including explicit null and unavailable values."""
    values = orjson.loads(stored)
    base = orjson.loads(base_stored) if base_stored is not None else None
    metrics = restore_metrics(_layout(layout), values[1], removed=values[2],
                              base_layout=_layout(base_layout) if base else (),
                              base_values=base[1] if base else ())
    metric = metrics.get("e2e", {})
    value = metric.get("statistics", {}).get("value")
    scale = {"s": 1, "ms": .001, "us": .000001, "ns": .000000001}.get(metric.get("unit"))
    if (metric.get("availability") != "available" or type(value) not in {int, float}
            or not math.isfinite(value) or value < 0 or scale is None):
        return None
    return value * scale
