"""Read-time ranking from persisted metric values; no timing formulas."""

import math

from .metric_codec import restore_turn_metrics


def saved_e2e_seconds(stored, layout, base_stored, base_layout):
    """Respect final-Turn patches, including explicit null and unavailable values."""
    metrics = restore_turn_metrics(stored, layout, base_stored, base_layout)
    metric = metrics.get("e2e", {})
    value = metric.get("statistics", {}).get("value")
    scale = {"s": 1, "ms": .001, "us": .000001, "ns": .000000001}.get(metric.get("unit"))
    if (metric.get("availability") != "available" or type(value) not in {int, float}
            or not math.isfinite(value) or value < 0 or scale is None):
        return None
    return value * scale
