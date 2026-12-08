"""Per-request latency formulas.

The measurement contract is standard-window-v15. v15 includes empty Chat
streams ending with an explicit stop and [DONE]. v14 includes complete empty
Completions streams in successful cohorts without inventing output events or
timestamps. v13 marks empty successful
token-mean cohorts unavailable. v11 adds Session arrival lag
qualification without changing v10 Request metrics. v9 added Effective/Active
time-weighted throughput and effective_latency. v10 keeps that and the v8
TTFT / ITL / TPOT / E2E units and denominators. It changes output-event
membership: a sample counts when ``output_components`` is non-zero. Chat and
Responses share that mask (content, reasoning, tool, refusal), so a Responses
reasoning or tool-argument delta is an output event. The in-memory row is
``(received_ns, delta_chars, output_components)``. The Saver schema declares the
SQLite schema version. v12 adds exact ramp/hold windows, load timing and
flow/phase occupancy metrics.
Older artifacts are rejected so different qualification and output-event
contracts are not mixed.

Timing points are client clocks. ``request_ns`` is request send. Output-event
timestamps are transport receive times of SSE frames whose component mask is
non-zero. ``delta_chars`` is size only. Chat still follows vLLM #62341
(``dcf8158cdc``) for which chat fields set a bit: truthy ``content``,
``reasoning``, ``tool_calls``, or ``function_call``, and ``content`` of ``""``
when ``role`` is absent. Role plus empty content, empty reasoning, empty
``tool_calls``, an empty delta with no bits, usage, finish, ping, and
``[DONE]`` are not output events. A token that renders as ``""`` still is.
Non-empty ``reasoning_content`` and a non-empty ``refusal`` are output events.
Zero-char tool announcements stay a measurement convention, not one token.
PyPI ``vllm==0.32.0`` and vLLM ``rust/src/bench`` (unchanged since 2026-10-06)
still count content-free ``choices`` frames.

- TTFT = first observable output event − request send. Public unit: s.
- ITL = adjacent output-event receive intervals, in array order. Public unit: ms.
  This is not a token interval. Equal timestamps stay 0.
- TPOT = (last output event − first output event) / (completion_tokens − 1).
  Public unit: ms. The numerator is the output-event span, equal to
  time_to_last_output − TTFT. It is not (protocol E2E − TTFT). The denominator
  stays server completion tokens minus 1, and still requires ``output_kind == text``.
- E2E = protocol completion − request send. Streaming success uses the
  ``[DONE]`` receive time. Public unit: s.

vLLM bench serve and SGLang bench_serving write TPOT as
``(latency − ttft) / (output_tokens − 1)``. Their ``latency`` end clock is not
this module's E2E. vLLM ``main`` read on 2026-10-18 (``da9134bc``) sets that
latency to the last ``choices`` frame; usage and ``[DONE]`` do not advance it.
``dcf8158cdc`` (#62341, 2026-10-19) keeps that algebra and stops content-free
chat frames from moving the clock. When the counted frames are this module's
output events, ``(E2EL − TTFT) / (tokens − 1)`` is this module's TPOT.
Substituting protocol E2E is not that formula. See
docs/serving-benchmark-metrics.md. Non-streaming TTFT is unavailable
(``non_streaming_response``), not copied from E2E. One completion token does
not become TPOT 0. Missing usage is not filled by a local tokenizer.

``server_queue_time`` and ``server_ttft`` are optional per-request diagnostics
from a vLLM ``metrics`` object (``#55809``). Public unit is seconds. They are
not client TTFT and are not inputs to the equations above.
"""

from __future__ import annotations

import math
import struct
from statistics import fmean

from perf_benchmark.plugins.metrics.standard.catalog import (
    METRIC_CATALOG,
    MetricDefinition,
    public_value,
)

from perf_benchmark.pipeline.contracts.results import ScalarMetricRecord


def _component_samples(fact):
    """Rows whose component mask is non-zero. Array order is the event index."""
    return tuple(sample for sample in fact.response_samples if sample[2])


def _observable(fact) -> bool:
    """Whether this turn has an output event.

    Stored samples decide. Text/non-text is not that test. When the sample
    list is already released, a text turn with a recorded event count still
    counts; a non-text turn does not invent events.
    """
    if fact.response_samples:
        return any(sample[2] for sample in fact.response_samples)
    return fact.output_kind == "text" and fact.output_event_count > 0


def _event_count(fact) -> int:
    if fact.response_samples:
        return len(_component_samples(fact))
    return fact.output_event_count


def unavailable(definition: MetricDefinition, reason: str) -> ScalarMetricRecord:
    return ScalarMetricRecord(
        unit=definition.unit,
        availability="unavailable",
        unavailable_reason=reason,
        source=None,
        statistics={name: None for name in definition.statistics},
    )


def scalar(
    definition: MetricDefinition,
    value: float | int | None,
    *,
    source: str | None = None,
    reason: str = "not_observed",
) -> ScalarMetricRecord:
    if value is None or not math.isfinite(float(value)):
        return unavailable(definition, reason)
    return ScalarMetricRecord(
        unit=definition.unit,
        availability="available",
        unavailable_reason=None,
        source=source,
        statistics={"value": public_value(definition, "value", value)},
    )


def integer(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# Internal handoff from the Chat/Completions decoder. Not token usage.
# The saver drops these keys before usage_json is written. Keep the set
# identical to perf_benchmark.plugins.saver.sqlite.entities.SERVER_TIMING_USAGE_KEYS.
SERVER_TIMING_USAGE_KEYS = frozenset(
    {
        "server_timing_seen",
        "server_queue_time_ms_bits",
        "server_ttft_ms_bits",
    }
)
_SERVER_TIMING_FIELDS = (
    ("server_queue_time", "server_queue_time_ms_bits"),
    ("server_ttft", "server_ttft_ms_bits"),
)
_SERVER_TIMING_DEFINITIONS = {
    name: MetricDefinition(name, "s", ("value",)) for name, _key in _SERVER_TIMING_FIELDS
}


def _ms_from_bits(bits):
    if type(bits) is not int:
        return None
    try:
        value = struct.unpack("<d", struct.pack("<q", bits))[0]
    except struct.error:
        return None
    if not math.isfinite(value):
        return None
    return value


def _server_request_metrics(usage):
    """Project vLLM per-request milliseconds into public seconds.

    The decoder stores IEEE bits of ``queue_time_ms`` and
    ``time_to_first_token_ms``. ``scalar`` divides a seconds-unit value by
    1000, which is the #55809 conversion. Both fields are omitted when the
    chunk had no usable metric. A missing side is null, not client TTFT.
    """
    if type(usage.get("server_timing_seen")) is not int or usage.get("server_timing_seen") != 1:
        return {}
    samples = tuple(
        (name, _ms_from_bits(usage[key]) if key in usage else None)
        for name, key in _SERVER_TIMING_FIELDS
    )
    if all(value is None for _name, value in samples):
        return {}
    return {
        name: scalar(
            _SERVER_TIMING_DEFINITIONS[name],
            value,
            source="server_per_request_metrics",
            reason="server_metric_not_reported",
        )
        for name, value in samples
    }


def request_values(fact):
    """Return internal millisecond samples. Public seconds are applied later.

    ``tpot`` divides the first-to-last output-event span by
    ``completion_tokens - 1``. A later usage chunk or ``[DONE]`` stays in
    ``response_drain`` and ``e2e`` and does not enter the TPOT numerator.
    """
    stream = fact.response_mode == "stream"
    text = fact.output_kind == "text"
    observable = _observable(fact)
    start, first, last, end = (
        fact.request_ns,
        fact.first_ns,
        fact.last_ns,
        fact.response_completed_ns,
    )
    prompt, completion = (
        integer(fact.usage.get("prompt_tokens")),
        integer(fact.usage.get("completion_tokens")),
    )
    ttft = (
        (first - start) / 1e6
        if stream and observable and start is not None and first is not None
        else None
    )
    e2e = (end - start) / 1e6 if start is not None and end is not None else None
    decode_ns = (
        last - first
        if stream
        and text
        and fact.output_event_count >= 2
        and first is not None
        and last is not None
        and last > first
        else None
    )
    decode_tokens = (
        completion - 1 if stream and text and completion is not None and completion > 1 else None
    )
    events = fact.output_event_count
    event_yield = ((completion - 1) / (events - 1)
                   if stream and text and completion is not None and completion >= events > 1 else None)
    return {
        "ttft": ttft,
        "tpot": decode_ns / 1e6 / decode_tokens
        if decode_ns is not None and decode_tokens is not None
        else None,
        "e2e": e2e,
        "time_to_last_output": (
            (last - start) / 1e6
            if stream and start is not None and last is not None
            else e2e
            if fact.response_mode == "non_stream"
            else None
        ),
        "response_drain": (end - last) / 1e6
        if stream and last is not None and end is not None and end >= last
        else None,
        "prefill_throughput": prompt / (ttft / 1000.0)
        if stream and text and prompt is not None and ttft is not None and ttft > 0
        else None,
        "decode_throughput": decode_tokens / (decode_ns / 1e9)
        if decode_tokens is not None and decode_ns is not None and decode_ns > 0
        else None,
        "turn_total_duration": (fact.turn_completed_ns - fact.total_started_ns) / 1e6
        if fact.turn_completed_ns is not None and fact.total_started_ns is not None
        else None,
        "decode_ns": decode_ns,
        "decode_tokens": decode_tokens,
        "output_tokens_per_event_estimate": event_yield,
        "speculative_acceptance_proxy": 1 - 1 / event_yield if event_yield is not None else None,
    }


def itl_values(fact):
    """Yield output-event intervals in milliseconds, in sample-array order.

    vLLM bench serve pools the same kind of list as ITL. Rows already have a
    non-zero component mask, so a content-free choices frame never appears.
    An empty-string token does. One network read may stamp several rows with
    the same ``received_ns``; that interval stays 0.
    """
    if fact.response_mode != "stream":
        return
    samples = _component_samples(fact)
    for previous, current in zip(samples, samples[1:]):
        yield (current[0] - previous[0]) / 1e6


def request_itl(fact, intervals):
    """Summarize the same observed event intervals used by Trial/Run ITL."""
    events = _event_count(fact)
    reason = (
        "non_streaming_response" if fact.response_mode == "non_stream" else
        "response_mode_not_observed" if fact.response_mode != "stream" else
        "non_text_output" if fact.output_kind != "text" and not _component_samples(fact) else
        "insufficient_output_events" if events < 2 else
        "no_samples" if not intervals else None
    )
    return ScalarMetricRecord(
        unit=METRIC_CATALOG["itl"].unit,
        availability="unavailable" if reason else "available",
        unavailable_reason=reason,
        source=None if reason else "protocol_output_event",
        statistics={"am": None if reason else fmean(intervals)},
    )


def request_metrics(turn, derived):
    values = (
        ("input_tokens", integer(turn.usage.get("prompt_tokens")), "server_usage"),
        ("output_tokens", integer(turn.usage.get("completion_tokens")), "server_usage"),
        ("ttft", derived["ttft"], "protocol_output_event"),
        ("tpot", derived["tpot"], "protocol_output_event+server_usage"),
        ("e2e", derived["e2e"], "client_clock"),
        ("turn_total_duration", derived["turn_total_duration"], "client_clock"),
        (
            "time_to_last_output",
            derived["time_to_last_output"],
            "protocol_output_event" if turn.response_mode == "stream" else "response_body_complete",
        ),
        ("response_drain", derived["response_drain"], "client_clock"),
        ("prefill_throughput", derived["prefill_throughput"], "server_usage"),
        ("decode_throughput", derived["decode_throughput"], "protocol_output_event+server_usage"),
        ("output_tokens_per_event_estimate", derived["output_tokens_per_event_estimate"], "estimated_protocol_events"),
        ("speculative_acceptance_proxy", derived["speculative_acceptance_proxy"], "estimated_protocol_events"),
    )
    metrics = {
        name: scalar(
            METRIC_CATALOG[name],
            value,
            source=source,
            reason=(
                "usage_not_reported"
                if name in {"input_tokens", "output_tokens"}
                else _turn_unavailable_reason(
                    name,
                    turn.response_mode,
                    turn.output_kind,
                    turn.output_event_count,
                    integer(turn.usage.get("completion_tokens")),
                    turn.first_ns,
                    turn.last_ns,
                    _observable(turn),
                )
            ),
        )
        for name, value, source in values
    }
    metrics.update(_server_request_metrics(turn.usage))
    return metrics


def _turn_unavailable_reason(
    name: str,
    mode: str | None,
    output_kind: str,
    events: int,
    completion: int | None,
    first_ns: object,
    last_ns: object,
    observable: bool,
) -> str:
    if name in {"output_tokens_per_event_estimate", "speculative_acceptance_proxy"}:
        if mode != "stream":
            return "non_streaming_response" if mode == "non_stream" else "response_mode_not_observed"
        if output_kind != "text":
            return "non_text_output"
        if completion is None:
            return "usage_not_reported"
        if completion <= 1:
            return "insufficient_output_tokens"
        if events <= 1:
            return "insufficient_output_events"
        return "output_events_exceed_tokens"
    if (
        name
        in {
            "ttft",
            "tpot",
            "response_drain",
            "prefill_throughput",
            "decode_throughput",
        }
        and mode == "non_stream"
    ):
        return "non_streaming_response"
    if name == "ttft":
        if not observable:
            return "non_text_output" if output_kind != "text" else "no_output_events"
        return "no_output_events" if not events else "usage_not_reported"
    if output_kind != "text" and name in {
        "tpot",
        "prefill_throughput",
        "decode_throughput",
    }:
        return "non_text_output"
    if name in {"response_drain", "prefill_throughput"}:
        return "no_output_events" if not events else "usage_not_reported"
    if name in {"tpot", "decode_throughput"}:
        if events < 2:
            return "insufficient_output_events"
        if completion is None:
            return "usage_not_reported"
        if completion <= 1:
            return "insufficient_output_tokens"
        if not isinstance(first_ns, int) or not isinstance(last_ns, int):
            return "decode_interval_not_observable"
        if last_ns <= first_ns:
            return "decode_interval_not_observable"
    return "not_observed"
