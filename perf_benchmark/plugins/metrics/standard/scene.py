"""Provisional overall figures derived from committed final-Turn results."""

from math import ceil, isfinite

from .catalog import METRIC_CATALOG


SCENE_METRICS = {
    "ttft": "p90", "tpot": "am", "itl": "am", "e2e": "am", "workload_rps": "value",
}


def scene_overview(samples):
    first = last = None
    ttft = []
    totals = dict.fromkeys(("tpot", "itl", "e2e"), 0.0)
    counts = dict.fromkeys(totals, 0)
    reasons = {name: set() for name in SCENE_METRICS}
    completed = 0
    for status, offered, started, response_completed, events, metrics in samples:
        start = offered if offered is not None else started
        if start is not None:
            first = start if first is None else min(first, start)
        if response_completed is not None:
            last = response_completed if last is None else max(last, response_completed)
            completed += status == "succeeded"
        if status != "succeeded" or started is None:
            continue
        for name in ("ttft", *totals):
            metric = metrics.get(name)
            if metric is None:
                continue
            value = metric["statistics"].get("am" if name == "itl" else "value")
            if (metric["availability"] != "available" or metric["unit"] != METRIC_CATALOG[name].unit
                    or value is None or not isfinite(value)):
                reasons[name].add(metric["unavailable_reason"] or "no_samples")
                continue
            if name == "ttft":
                ttft.append(value)
            else:
                # A Turn mean represents one sample except for ITL, where each
                # consecutive pair of observed output events contributes an interval.
                weight = max(0, (events or 0) - 1) if name == "itl" else 1
                totals[name] += value * weight
                counts[name] += weight

    if first is None:
        return []
    ttft.sort()
    values = {
        "ttft": ttft[ceil(.9 * len(ttft)) - 1] if ttft else None,
        **{name: totals[name] / count if count else None for name, count in counts.items()},
        "workload_rps": completed * 1e9 / (last - first) if last is not None and last > first else None,
    }
    return [
        {
            "metric": name, "statistic": statistic, "value": values[name], "unit": METRIC_CATALOG[name].unit,
            "availability": "available" if values[name] is not None else "unavailable",
            "reason": (next(iter(reasons[name])) if len(reasons[name]) == 1 else "no_samples")
            if values[name] is None else None,
        }
        for name, statistic in SCENE_METRICS.items()
    ]
