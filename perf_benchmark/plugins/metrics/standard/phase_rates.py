"""Effective and Active time-weighted phase rates.

Effective = Σ(v_i Δt_i) / (window_end − window_start).
Active uses the same numerator and keeps only Δt where phase concurrency > 0.

v(t) is the sum of per-request phase rates. Prefill occupies
[request_ns, first_output_ns) at the existing prefill_throughput rate.
Decode occupies [first_output_ns, last_output_ns) at the existing
decode_throughput rate. Total is the sum of those two step functions.
Record arithmetic means are left untouched.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PhaseSeries:
    intervals: tuple[tuple[int, int, float], ...]
    known: int
    missing: int


def integrate_intervals(
    intervals: tuple[tuple[int, int, float], ...] | list[tuple[int, int, float]],
    start: int,
    end: int,
) -> tuple[float, int]:
    """Return (tokens, active_ns) for a half-open window.

    Each interval is [begin, end) at a constant tokens/second rate. The sweep
    clips to [start, end). Idle gaps, where concurrency is zero, add neither
    tokens nor active time. Overlapping intervals add their rates and share
    the union of their clocks.
    """
    if end <= start:
        return 0.0, 0
    grouped: dict[int, list[float | int]] = {}
    for begin, stop, rate in intervals:
        if rate < 0 or rate != rate or rate in {float("inf"), float("-inf")}:
            continue
        lo = begin if begin > start else start
        hi = stop if stop < end else end
        if hi <= lo:
            continue
        left = grouped.get(lo)
        if left is None:
            grouped[lo] = [rate, 1]
        else:
            left[0] = float(left[0]) + rate
            left[1] = int(left[1]) + 1
        right = grouped.get(hi)
        if right is None:
            grouped[hi] = [-rate, -1]
        else:
            right[0] = float(right[0]) - rate
            right[1] = int(right[1]) - 1
    if not grouped:
        return 0.0, 0
    stamps = sorted(grouped)
    current_rate = 0.0
    count = 0
    tokens = 0.0
    active = 0
    for current, nxt in zip(stamps, stamps[1:]):
        delta_rate, delta_count = grouped[current]
        current_rate += float(delta_rate)
        count += int(delta_count)
        if count < 0:
            raise RuntimeError("phase concurrency went negative")
        dt = nxt - current
        if dt <= 0 or count == 0:
            continue
        tokens += current_rate * dt / 1e9
        active += dt
    return tokens, active


def classify_phases(rows, start: int, end: int) -> tuple[PhaseSeries, PhaseSeries]:
    """Split succeeded rows into prefill and decode intervals that meet the window."""
    prefill: list[tuple[int, int, float]] = []
    decode: list[tuple[int, int, float]] = []
    prefill_known = prefill_missing = decode_known = decode_missing = 0
    for mode, kind, request_ns, first_ns, last_ns, prompt, completion, prefill_rate, decode_rate in rows:
        if mode != "stream" or kind != "text":
            continue
        if (
            isinstance(request_ns, int)
            and isinstance(first_ns, int)
            and first_ns > request_ns
            and request_ns < end
            and first_ns > start
        ):
            if prefill_rate is not None and prefill_rate >= 0:
                prefill_known += 1
                prefill.append((request_ns, first_ns, float(prefill_rate)))
            elif prompt is None:
                prefill_missing += 1
        if (
            isinstance(first_ns, int)
            and isinstance(last_ns, int)
            and last_ns > first_ns
            and first_ns < end
            and last_ns > start
        ):
            if decode_rate is not None and decode_rate > 0:
                decode_known += 1
                decode.append((first_ns, last_ns, float(decode_rate)))
            elif completion is None:
                decode_missing += 1
    return (
        PhaseSeries(tuple(prefill), prefill_known, prefill_missing),
        PhaseSeries(tuple(decode), decode_known, decode_missing),
    )


def phase_rates(
    series: PhaseSeries,
    start: int,
    end: int,
    empty_reason: str,
) -> tuple[float | None, float | None, str | None]:
    """Return (effective, active, unavailable_reason)."""
    if series.missing and series.known:
        return None, None, "partial_usage"
    if series.missing:
        return None, None, "usage_not_reported"
    if not series.known or end <= start:
        return None, None, empty_reason
    tokens, active_ns = integrate_intervals(series.intervals, start, end)
    if active_ns <= 0:
        return None, None, empty_reason
    span = end - start
    return tokens / (span / 1e9), tokens / (active_ns / 1e9), None


def total_rates(
    prefill: PhaseSeries,
    decode: PhaseSeries,
    start: int,
    end: int,
    prefill_reason: str | None,
    decode_reason: str | None,
) -> tuple[float | None, float | None, str | None]:
    """Combine phases. A missing token count blocks the total; an absent phase does not.

    ``None`` means that phase was measured. Pass the phase's own unavailable
    reason, not the request-start cohort's empty reason, or a cohort that lacks
    usage can hide an overlapping phase that has it.
    """
    blocked = {prefill_reason, decode_reason} & {"partial_usage", "usage_not_reported"}
    if blocked:
        return None, None, "partial_usage" if "partial_usage" in blocked else "usage_not_reported"
    intervals = (
        (prefill.intervals if prefill.known else ())
        + (decode.intervals if decode.known else ())
    )
    if not intervals:
        return None, None, prefill_reason or decode_reason or "no_samples"
    tokens, active_ns = integrate_intervals(intervals, start, end)
    if active_ns <= 0 or end <= start:
        return None, None, prefill_reason
    span = end - start
    return tokens / (span / 1e9), tokens / (active_ns / 1e9), None
