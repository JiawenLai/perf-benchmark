"""Serving goodput for ``--goodput`` / ``goodput_slos``.

``serving-goodput-v2`` follows GuideLLM #1270 populations
(https://github.com/vllm-project/guidellm/issues/1270) on tip
``6ca1b874b4bbf6c4f446bbc8f15d4a94bca7fda2``. It does not change the published
TTFT, ITL, TPOT, or E2E equations (``standard-window-v13``).

Per configured objective, the denominator is errored requests plus successful
requests that have that objective's measurement. Cancelled requests are
excluded. A success missing the measurement is excluded from that objective
only. A measured success conforms when the observation is ``<=`` the SLO in
milliseconds.

Combined attainment requires every configured objective. Errors are
non-conforming. Cancelled requests, and successes missing any required
measurement, are excluded from the combined denominator.

``output_len <= 1`` observes TPOT as 0 for this check only. Otherwise TPOT is
``(e2e_ms - ttft_ms) / (output_len - 1)``. Published TPOT stays the text span
and stays unavailable for a single output token. This is the tip rule;
GuideLLM leaves a single-token TPOT undetermined.

``output_token_goodput`` sums server ``completion_tokens`` of successes that
meet every configured objective, divided by the same window duration as
``request_goodput``. The request-start cohort contributes each request's full
token count, the same way ``workload_completion`` refuses to prorate or invent
tokens. Streaming-chunk, iteration, and tokenizer counts are never substituted.
A combined-conforming success with no usage makes the rate unavailable
(``usage_not_reported``). An evaluable population whose conforming tokens sum
to zero is ``0.0``. No objectives, no combined population, or a non-positive
duration is unavailable rather than zero.

SGLang #40881: a server abort recorded as success can still count as good when
it meets the SLOs. This module does not reclassify recorded success.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from perf_benchmark.pipeline.contracts.results import MetricPoint

GOODPUT_SLO_METRICS = ("ttft", "tpot", "e2el")
FORMULA_VERSION = "serving-goodput-v2"
SOURCE = "guidellm_goodput"
_NO_POPULATION = "no_determined_requests"


@dataclass(frozen=True, slots=True)
class RequestOutput:
    """One recorded request. Times are seconds. ``output_len`` is server completion tokens."""

    success: bool
    ttft: float | None
    latency: float | None
    output_len: int | None
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class Population:
    conforming: int
    determined: int

    @property
    def attainment(self) -> float | None:
        if self.determined == 0:
            return None
        return self.conforming / self.determined


@dataclass(frozen=True, slots=True)
class GoodputScore:
    combined: Population
    by_metric: dict[str, Population]
    # None when any combined-conforming success did not report completion tokens.
    # Zero when the evaluable population has no conforming tokens.
    conforming_tokens: int | None


@dataclass(frozen=True, slots=True)
class GoodputMetrics:
    goodput_slos_ms: dict[str, float]
    request_goodput: float | None
    slo_attainment: float | None
    slo_attainment_by_metric: dict[str, float | None]
    score: GoodputScore
    output_token_goodput: float | None
    output_token_unavailable_reason: str | None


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
    """Millisecond observations. Internal samples are already milliseconds.

    ``output_len <= 1`` sets TPOT to 0 for the SLO check only.
    """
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


def _status(value: object) -> str:
    if value is True or value == "succeeded":
        return "succeeded"
    if value == "cancelled":
        return "cancelled"
    return "failed"


def score_recorded(
    rows: Sequence[tuple], goodput_slos: Mapping[str, float],
) -> GoodputScore:
    """Score one request-start cohort.

    Each row is ``(status, ttft_ms, e2e_ms, completion_tokens)``. ``status``
    may be ``succeeded``, ``failed``, or ``cancelled``. A boolean is accepted
    for the older success flag: true is succeeded and false is failed.
    """
    names = tuple(goodput_slos)
    conforming = {name: 0 for name in names}
    determined = {name: 0 for name in names}
    combined_conforming = 0
    combined_determined = 0
    tokens = 0
    tokens_missing = False
    for status, ttft_ms, e2e_ms, output_len in rows:
        kind = _status(status)
        if kind == "cancelled":
            continue
        if kind != "succeeded":
            for name in names:
                determined[name] += 1
            combined_determined += 1
            continue
        observed = observed_ms(ttft_ms, e2e_ms, output_len)
        verdicts = {
            name: None if name not in observed else observed[name] <= slo
            for name, slo in goodput_slos.items()
        }
        for name, verdict in verdicts.items():
            if verdict is None:
                continue
            determined[name] += 1
            conforming[name] += int(verdict)
        if any(verdict is None for verdict in verdicts.values()):
            continue
        combined_determined += 1
        if all(verdicts.values()):
            combined_conforming += 1
            if output_len is None:
                tokens_missing = True
            else:
                tokens += int(output_len)
    return GoodputScore(
        combined=Population(combined_conforming, combined_determined),
        by_metric={
            name: Population(conforming[name], determined[name]) for name in names
        },
        conforming_tokens=None if tokens_missing else tokens,
    )


def _duration_ok(duration_s) -> bool:
    return duration_s is not None and math.isfinite(float(duration_s)) and float(duration_s) > 0


def _token_goodput(score: GoodputScore, duration_s) -> tuple[float | None, str | None]:
    if not _duration_ok(duration_s):
        return None, "non_positive_duration"
    if score.combined.determined == 0:
        return None, _NO_POPULATION
    if score.conforming_tokens is None:
        return None, "usage_not_reported"
    return score.conforming_tokens / float(duration_s), None


def calculate_goodput(
    outputs: Sequence[RequestOutput], goodput_slos: Mapping[str, float], dur_s: float,
) -> GoodputMetrics:
    """GuideLLM #1270 populations with the tip ``output_len <= 1`` TPOT rule."""
    rows = [
        (
            "cancelled" if output.cancelled else "succeeded" if output.success else "failed",
            None if output.ttft is None else output.ttft * 1000,
            None if output.latency is None else output.latency * 1000,
            output.output_len,
        )
        for output in outputs
    ]
    score = score_recorded(rows, goodput_slos)
    request_goodput = None
    if _duration_ok(dur_s) and score.combined.determined:
        request_goodput = score.combined.conforming / float(dur_s)
    token_value, token_reason = _token_goodput(score, dur_s)
    return GoodputMetrics(
        goodput_slos_ms=dict(goodput_slos),
        request_goodput=request_goodput,
        slo_attainment=score.combined.attainment,
        slo_attainment_by_metric={
            name: population.attainment for name, population in score.by_metric.items()
        },
        score=score,
        output_token_goodput=token_value,
        output_token_unavailable_reason=token_reason,
    )


def _unit(name: str) -> str:
    if name == "request_goodput":
        return "req/s"
    if name == "output_token_goodput":
        return "tok/s"
    if name.startswith("goodput_slo_"):
        return "ms"
    if name.startswith("slo_conforming") or name.startswith("slo_determined"):
        return "requests"
    return "ratio"


def _metric_names(slos: Mapping[str, float]) -> tuple[str, ...]:
    names = [
        "request_goodput",
        "output_token_goodput",
        "slo_attainment",
        "slo_conforming",
        "slo_determined",
    ]
    for name in slos:
        names.append(f"slo_attainment_{name}")
        names.append(f"slo_conforming_{name}")
        names.append(f"slo_determined_{name}")
        names.append(f"goodput_slo_{name}_ms")
    return tuple(names)


def _point(
    scope_id, window, metric, value, availability, reason, valid, expected,
) -> MetricPoint:
    missing = None
    if valid is not None and expected is not None:
        missing = max(0, int(expected) - int(valid))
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
        valid,
        expected,
        missing,
    )


def _count_point(scope_id, window, metric, count: int) -> MetricPoint:
    return _point(scope_id, window, metric, float(count), "available", None, count, count)


def _ratio_point(scope_id, window, metric, population: Population) -> MetricPoint:
    if population.determined == 0:
        return _point(
            scope_id, window, metric, None, "unavailable", _NO_POPULATION, 0, 0,
        )
    return _point(
        scope_id, window, metric, population.attainment, "available", None,
        population.conforming, population.determined,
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
            _point(scope_id, window, name, None, "unavailable", reason, None, None)
            for name in _metric_names(slos)
        ]
    score = score_recorded(rows, slos)
    points = []
    if not _duration_ok(duration_s):
        points.append(_point(
            scope_id, window, "request_goodput", None, "unavailable", "non_positive_duration",
            score.combined.conforming, score.combined.determined,
        ))
    elif score.combined.determined == 0:
        points.append(_point(
            scope_id, window, "request_goodput", None, "unavailable", _NO_POPULATION, 0, 0,
        ))
    else:
        points.append(_point(
            scope_id, window, "request_goodput",
            score.combined.conforming / float(duration_s), "available", None,
            score.combined.conforming, score.combined.determined,
        ))
    token_value, token_reason = _token_goodput(score, duration_s)
    points.append(_point(
        scope_id, window, "output_token_goodput", token_value,
        "available" if token_reason is None else "unavailable", token_reason,
        score.combined.conforming, score.combined.determined,
    ))
    points.append(_ratio_point(scope_id, window, "slo_attainment", score.combined))
    points.append(_count_point(scope_id, window, "slo_conforming", score.combined.conforming))
    points.append(_count_point(scope_id, window, "slo_determined", score.combined.determined))
    for name, population in score.by_metric.items():
        points.append(_ratio_point(scope_id, window, f"slo_attainment_{name}", population))
        points.append(_count_point(scope_id, window, f"slo_conforming_{name}", population.conforming))
        points.append(_count_point(scope_id, window, f"slo_determined_{name}", population.determined))
    for name, slo in slos.items():
        points.append(_point(
            scope_id, window, f"goodput_slo_{name}_ms", float(slo), "available", None, None, None,
        ))
    return points
