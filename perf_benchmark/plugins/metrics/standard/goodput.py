"""Request goodput aligned with SGLang ``benchmark/goodput.py``.

Pinned to SGLang #43967 commit ``3671503e44`` (main only; not in
``sglang==0.5.22``). A request is good only when it succeeded and every listed
SLO holds. Failed requests are never good. ``sent`` keeps those failures.

``output_len <= 1`` observes TPOT as 0. Otherwise TPOT is
``(latency - ttft) / (output_len - 1)``. Milliseconds are ``ttft * 1000``,
``tpot * 1000``, and ``e2el = latency * 1000``. ``latency`` is the recorded
E2E. This module does not change the published TTFT, ITL, TPOT, or E2E
equations. Published TPOT stays the text span; this SLO TPOT follows
goodput.py and can include protocol completion.

SGLang #40881: a server abort recorded as success (including an abort inside
HTTP 200) can still count as good when it meets the SLOs. This module does
not reclassify recorded success.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from perf_benchmark.pipeline.contracts.results import MetricPoint

GOODPUT_SLO_METRICS = ("ttft", "tpot", "e2el")
FORMULA_VERSION = "serving-goodput-v1"
SOURCE = "sglang_goodput"


@dataclass(frozen=True, slots=True)
class RequestOutput:
    """One recorded request. Times are seconds, as in SGLang ``RequestFuncOutput``."""

    success: bool
    ttft: float
    latency: float
    output_len: int


@dataclass(frozen=True, slots=True)
class GoodputMetrics:
    goodput_slos_ms: dict[str, float]
    request_goodput: float
    slo_attainment: float
    slo_attainment_by_metric: dict[str, float]


def parse_goodput_pair(pair: str) -> tuple[str, float]:
    """Parse one ``KEY:VALUE`` SLO. VALUE is a finite number of milliseconds > 0."""
    name, separator, raw = str(pair).partition(":")
    if not separator or name not in GOODPUT_SLO_METRICS:
        allowed = ", ".join(GOODPUT_SLO_METRICS)
        raise ValueError(f"expected KEY:VALUE with KEY in {allowed}, got {pair!r}")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"expected a finite float > 0, got {raw!r}") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"expected a finite float > 0, got {raw!r}")
    return name, value


def parse_goodput_slos(value: object) -> dict[str, float]:
    if not isinstance(value, Mapping) or not value:
        raise ValueError("goodput_slos must be a non-empty object")
    unknown = set(value) - set(GOODPUT_SLO_METRICS)
    if unknown:
        raise ValueError(f"unsupported goodput SLO: {sorted(unknown)[0]}")
    parsed: dict[str, float] = {}
    for name, raw in value.items():
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError(f"goodput SLO {name} must be a finite number of milliseconds > 0")
        if not math.isfinite(float(raw)) or float(raw) <= 0:
            raise ValueError(f"goodput SLO {name} must be a finite number of milliseconds > 0")
        parsed[str(name)] = float(raw)
    return parsed


def observed_ms(ttft_ms, e2e_ms, output_len) -> dict[str, float]:
    """Millisecond observations. Internal samples are already milliseconds."""
    observed: dict[str, float] = {}
    if ttft_ms is not None:
        observed["ttft"] = float(ttft_ms)
    if e2e_ms is not None:
        observed["e2el"] = float(e2e_ms)
    if output_len is not None and output_len <= 1:
        observed["tpot"] = 0.0
    elif output_len is not None and output_len > 1 and ttft_ms is not None and e2e_ms is not None:
        observed["tpot"] = (float(e2e_ms) - float(ttft_ms)) / (int(output_len) - 1)
    return observed


def score_recorded(
    rows: Sequence[tuple], goodput_slos: Mapping[str, float],
) -> tuple[int, dict[str, int]]:
    """Count good requests and per-SLO hits.

    Each row is ``(success, ttft_ms, e2e_ms, output_len)``. A missing
    observation does not meet the SLO that needs it. Failures increment neither
    count. The caller keeps every row in ``sent``.
    """
    num_good = 0
    num_met = {name: 0 for name in goodput_slos}
    for success, ttft_ms, e2e_ms, output_len in rows:
        if not success:
            continue
        observed = observed_ms(ttft_ms, e2e_ms, output_len)
        met = [
            name for name, slo in goodput_slos.items()
            if name in observed and observed[name] <= slo
        ]
        for name in met:
            num_met[name] += 1
        if len(met) == len(goodput_slos):
            num_good += 1
    return num_good, num_met


def calculate_goodput(
    outputs: Sequence[RequestOutput], goodput_slos: Mapping[str, float], dur_s: float,
) -> GoodputMetrics:
    """Same arithmetic as SGLang ``calculate_goodput``."""
    rows = [
        (output.success, output.ttft * 1000, output.latency * 1000, output.output_len)
        for output in outputs
    ]
    num_good, num_met = score_recorded(rows, goodput_slos)
    sent = len(outputs)
    return GoodputMetrics(
        goodput_slos_ms=dict(goodput_slos),
        request_goodput=num_good / dur_s,
        slo_attainment=num_good / sent,
        slo_attainment_by_metric={name: count / sent for name, count in num_met.items()},
    )


def _unit(name: str) -> str:
    if name == "request_goodput":
        return "req/s"
    if name.startswith("goodput_slo_"):
        return "ms"
    return "ratio"


def _metric_names(slos: Mapping[str, float]) -> tuple[str, ...]:
    names = ["request_goodput", "slo_attainment"]
    for name in slos:
        names.append(f"slo_attainment_{name}")
        names.append(f"goodput_slo_{name}_ms")
    return tuple(names)


def _point(scope_id, window, metric, value, availability, reason, sent) -> MetricPoint:
    return MetricPoint(
        "trial",
        scope_id,
        window,
        metric,
        "value",
        value,
        _unit(metric),
        FORMULA_VERSION,
        availability,
        reason,
        SOURCE if availability == "available" else None,
        sent,
        sent,
        0 if sent is not None else None,
    )


def serving_goodput_points(
    scope_id, window, rows, slos: Mapping[str, float], duration_s, unavailable_reason=None,
) -> list[MetricPoint]:
    """Trial metric points for one window. Empty when no SLOs are configured."""
    if not slos:
        return []
    if unavailable_reason is not None or rows is None:
        reason = unavailable_reason or "not_observed"
        return [
            _point(scope_id, window, name, None, "unavailable", reason, None)
            for name in _metric_names(slos)
        ]
    num_good, num_met = score_recorded(rows, slos)
    sent = len(rows)
    points = []
    duration_ok = duration_s is not None and math.isfinite(float(duration_s)) and float(duration_s) > 0
    if duration_ok:
        points.append(_point(
            scope_id, window, "request_goodput", num_good / float(duration_s), "available", None, sent,
        ))
    else:
        points.append(_point(
            scope_id, window, "request_goodput", None, "unavailable", "non_positive_duration", sent,
        ))
    if sent == 0:
        points.append(_point(scope_id, window, "slo_attainment", None, "unavailable", "no_requests_sent", 0))
        for name in slos:
            points.append(_point(
                scope_id, window, f"slo_attainment_{name}", None, "unavailable", "no_requests_sent", 0,
            ))
    else:
        points.append(_point(scope_id, window, "slo_attainment", num_good / sent, "available", None, sent))
        for name, count in num_met.items():
            points.append(_point(
                scope_id, window, f"slo_attainment_{name}", count / sent, "available", None, sent,
            ))
    for name, slo in slos.items():
        points.append(_point(
            scope_id, window, f"goodput_slo_{name}_ms", float(slo), "available", None, None,
        ))
    return points
