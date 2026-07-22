from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

MetricView = tuple[str, str, tuple[str, ...], str]

COMPARISON_METRICS: tuple[MetricView, ...] = (
    ("request_throughput", "Request throughput", ("request_throughput",), "higher"),
    ("output_token_throughput", "Output token throughput", ("output_token_throughput",), "higher"),
    ("ttft_p95_ms", "TTFT p95 (ms)", ("ttft", "p95"), "lower"),
    ("e2e_p95_ms", "E2E p95 (ms)", ("e2e", "p95"), "lower"),
    ("tpot_p95_ms", "TPOT p95 (ms)", ("tpot", "p95"), "lower"),
)

_ALIASES = {
    "output_throughput": (("output_token_throughput",), "higher"),
    "mean_TTFT": (("ttft", "mean"), "lower"),
    "mean_TPOT": (("tpot", "mean"), "lower"),
    "mean_ITL": (("itl", "mean"), "lower"),
    "mean_E2EL": (("e2e", "mean"), "lower"),
    "mean_decode_throughput": (("decode_throughput", "mean"), "higher"),
    "harmonic_decode_throughput": (("decode_throughput_harmonic_mean",), "higher"),
    "mean_prefill_throughput": (("prefill_throughput", "mean"), "higher"),
}
_FAMILIES = {
    "ttft": ("ttft", "TTFT", "lower"),
    "tpot": ("tpot", "TPOT", "lower"),
    "itl": ("itl", "ITL", "lower"),
    "e2el": ("e2e", "E2EL", "lower"),
    "decode": ("decode_throughput", "decode_throughput", "higher"),
    "decode_throughput": ("decode_throughput", "decode_throughput", "higher"),
    "prefill": ("prefill_throughput", "prefill_throughput", "higher"),
    "prefill_throughput": ("prefill_throughput", "prefill_throughput", "higher"),
}
_STATS = {"mean", "trimmed_mean_10pct", "median", "std", "min", "max", "p1", "p5", "p10", "p50", "p90", "p95", "p99"}


@dataclass(frozen=True, slots=True)
class QualityLimitResult:
    run_id: str
    ttft_limit_ms: float
    decode_min: float
    maximum_acceptable_concurrency: float


def resolve_metrics(
    metrics: tuple[str, ...], stats: tuple[str, ...], lower: tuple[str, ...] = ()
) -> tuple[MetricView, ...]:
    if not metrics and not stats:
        return COMPARISON_METRICS
    views = [_stat_view(entry) for entry in stats]
    known = {name: (label, path, direction) for name, label, path, direction in COMPARISON_METRICS}
    for raw in metrics:
        if ":" in raw:
            views.append(_stat_view(raw))
        elif raw.lower() in _FAMILIES:
            family, label, direction = _FAMILIES[raw.lower()]
            views.append((f"mean_{label}", f"mean_{label}", (family, "mean"), direction))
        else:
            label, path, direction = known.get(raw, (raw, *_ALIASES.get(raw, ((raw,), "higher"))))
            views.append((raw, label, path, "lower" if raw in lower else direction))
    return tuple(dict.fromkeys(views))


def percent_changes(cells: Sequence[Any | None], metrics: Sequence[MetricView]):
    focus = cells[0]
    changes: list[Mapping[str, float | None]] = [{}]
    for baseline in cells[1:]:
        values = {}
        for name, _label, _path, _direction in metrics:
            first = focus.metrics[name] if focus else None
            base = baseline.metrics[name] if baseline else None
            values[name] = (
                None
                if first is None or base is None
                else (0.0 if base == 0 else (first - base) / base * 100)
            )
        changes.append(values)
    return tuple(changes)


def quality_limit_results(
    rows: Sequence[Any],
    run_ids: tuple[str, ...],
    metrics: Sequence[MetricView],
    thresholds: tuple[float, float] | None,
) -> tuple[QualityLimitResult, ...]:
    if thresholds is None or not {"mean_TTFT", "mean_decode_throughput"} <= {
        metric[0] for metric in metrics
    }:
        return ()
    ttft_limit, decode_limit = thresholds
    maxima = [0.0] * len(run_ids)
    for row in rows:
        concurrency = row.workload_config.get("batch", row.workload_config.get("concurrency"))
        if not isinstance(concurrency, (int, float)):
            continue
        for index, cell in enumerate(row.cells):
            ttft = cell.metrics.get("mean_TTFT") if cell else None
            decode = cell.metrics.get("mean_decode_throughput") if cell else None
            if (
                ttft is not None
                and decode is not None
                and ttft <= ttft_limit
                and decode >= decode_limit
            ):
                maxima[index] = max(maxima[index], float(concurrency))
    return tuple(
        QualityLimitResult(run_id, ttft_limit, decode_limit, value)
        for run_id, value in zip(run_ids, maxima)
    )


def _stat_view(entry: str) -> MetricView:
    try:
        family_name, statistic = entry.split(":", 1)
        family, label, direction = _FAMILIES[family_name.lower()]
    except (ValueError, KeyError) as error:
        raise ValueError(f"metric statistic must be FAMILY:STAT: {entry}") from error
    stat = statistic.lower()
    if stat not in _STATS:
        raise ValueError(f"unsupported metric statistic: {entry}")
    name = f"{stat.upper() if stat.startswith('p') else stat}_{label}"
    return name, name, (family, stat), direction
