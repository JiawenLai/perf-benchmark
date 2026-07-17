from __future__ import annotations

from perf_benchmark.core.runtime import RequestOutcome, RequestResult


FORMULA_VERSION = "1"


def request_metric_samples(result: RequestResult) -> list[tuple[str, float]]:
    if result.outcome is not RequestOutcome.SUCCESS:
        return []
    samples: list[tuple[str, float]] = []
    e2e_ns = result.completed_offset_ns - result.started_offset_ns
    samples.append(("e2e_ms", e2e_ns / 1_000_000))
    if result.first_output_offset_ns is None:
        return samples

    ttft_ns = result.first_output_offset_ns - result.started_offset_ns
    samples.append(("ttft_ms", ttft_ns / 1_000_000))
    completion_tokens = result.completion_tokens or 0
    decode_ns = result.completed_offset_ns - result.first_output_offset_ns
    if completion_tokens > 1:
        samples.append(("tpot_ms", decode_ns / (completion_tokens - 1) / 1_000_000))
    if completion_tokens > 0 and decode_ns > 0:
        samples.append(("decode_throughput", completion_tokens / (decode_ns / 1e9)))
    samples.extend(
        ("itl_ms", (current - previous) / 1_000_000)
        for previous, current in zip(result.token_offsets_ns, result.token_offsets_ns[1:])
    )
    return samples

