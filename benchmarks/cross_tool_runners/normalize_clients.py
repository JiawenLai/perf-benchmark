"""Project upstream reports onto explicit comparison names without changing formulas.

Original report files remain authoritative. A canonical name only identifies a
candidate comparison; population, timing boundary and observation window are
retained so the comparison harness can reject incompatible definitions.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _count(value: object) -> int | None:
    number = value if isinstance(value, int) and not isinstance(value, bool) else _number(value)
    if number is None:
        return None
    if number < 0:
        raise ValueError(f"Invalid native count: {value!r}")
    if isinstance(number, int):
        return number
    integer = round(number)
    if number != integer:
        # Native mean*count summaries can finish one floating ULP from an integer.
        # Never invent a zero or accept fractional counts at coarse precision.
        ulp = math.ulp(number)
        if integer == 0 or ulp >= 0.5 or abs(number - integer) > ulp:
            raise ValueError(f"Invalid native count: {value!r}")
    return integer


def _read(path: Path) -> Any:
    return json.loads(path.read_text())


def _entry(
    value: object, *, unit: str, name: str, native: dict, native_unit: str,
    window: dict, population: str, definition: str, statistic: str = "mean",
    scale: float = 1.0,
) -> dict | None:
    number = _number(value)
    if number is None:
        return None
    return {
        "value": number * scale, "unit": unit, "native_name": name,
        "native_unit": native_unit, "statistic": statistic,
        "native_statistics": native, "scale_to_comparison_unit": scale,
        "population": population, "window": window, "definition": definition,
    }


def normalize_guidellm(directory: Path) -> dict:
    path = directory / "benchmarks.json"
    report = _read(path)
    if len(report["benchmarks"]) != 1:
        raise ValueError("Comparison requires exactly one GuideLLM benchmark")
    benchmark = report["benchmarks"][0]
    native = benchmark["metrics"]
    totals = benchmark["scheduler_metrics"]["requests_made"]
    measured_totals = native["request_totals"]
    window = {
        "kind": "native_measurement_period",
        "start": benchmark["scheduler_metrics"]["measure_start_time"],
        "end": benchmark["scheduler_metrics"]["measure_end_time"],
        "clock": "unix_seconds",
    }
    stream = _read(directory / "scenario.json")["spec"]["backend"]["stream"]
    counts = {
        "submitted": _count(totals["total"]),
        "succeeded": _count(totals["successful"]),
        "failed": _count(totals["errored"]),
        "incomplete": _count(totals["incomplete"]),
        "input_tokens": _count(native["prompt_token_count"]["successful"]["total_sum"]),
        "output_tokens": _count(native["output_token_count"]["successful"]["total_sum"]),
    }
    metric_specs = [
        ("e2e_ms", "request_latency", "ms", "sec", 1000.0,
         "request_end - request_start"),
        ("request_throughput", "requests_per_second", "requests/s", "requests/s", 1.0,
         "successful completions over native measurement period"),
        ("output_token_throughput", "output_tokens_per_second", "tokens/s", "tokens/s", 1.0,
         "native output-token timeline rate distribution; retain its own timeline bounds"),
    ]
    if stream:
        metric_specs.extend([
            ("ttft_ms", "time_to_first_token_ms", "ms", "ms", 1.0,
             "first nonempty output iteration - request_start"),
            ("tpot_ms", "inter_token_latency_ms", "ms", "ms", 1.0,
             "(last content iteration - first content iteration)/(output_tokens - 1); token-weighted mean"),
        ])
    metrics = {}
    for canonical, name, unit, native_unit, scale, definition in metric_specs:
        summary = native.get(name, {}).get("successful")
        if not isinstance(summary, dict) or not summary.get("count"):
            continue
        item = _entry(
            summary.get("mean"), unit=unit, name=f"metrics.{name}.successful.mean",
            native=summary, native_unit=native_unit, scale=scale,
            window={
                "kind": "native_output_token_event_span",
                "start": None, "end": None,
                "reason": "per-token timestamps reconstructed internally by GuideLLM; exact rate-window endpoints not exported",
            } if canonical == "output_token_throughput" else window,
            population="successful requests", definition=definition,
        )
        if item is not None:
            metrics[canonical] = item
    return {
        "tool": "guidellm", "counts": counts, "metrics": metrics,
        "measured_counts": measured_totals,
        "count_semantics": "all terminal requests from scheduler requests_made; token totals from successful requests within native measurement period",
        "native_completion": {
            key: benchmark["scheduler_state"].get(key) for key in (
                "created_requests", "queued_requests", "pending_requests", "processing_requests",
                "processed_requests", "end_processing_time",
            )
        },
        "stream": stream,
        "unavailable": {
            "itl_ms": "GuideLLM report exports per-request mean token spacing, not a pooled content-event-gap distribution",
            **({"ttft_ms": "non_streaming_response", "tpot_ms": "non_streaming_response"} if not stream else {}),
        },
        "raw": {"native_report": str(path.resolve()), "request_records": str(path.resolve()),
                "request_records_pointer": "benchmarks[0].requests", "native_request_totals": totals,
                "native_measured_request_totals": measured_totals},
    }


def normalize_aiperf(directory: Path) -> dict:
    path = directory / "artifacts/profile_export_aiperf.json"
    native = _read(path)
    succeeded = _count((native.get("request_count") or {}).get("avg"))
    failed = _count((native.get("error_request_count") or {}).get("avg"))
    if failed is None and isinstance(native.get("error_summary"), list):
        values = [_count(item.get("count")) for item in native["error_summary"]]
        if all(value is not None for value in values):
            failed = sum(values)
    counts = {
        "submitted": succeeded + failed if succeeded is not None and failed is not None else None,
        "succeeded": succeeded, "failed": failed,
        "input_tokens": _count((native.get("total_isl") or {}).get("avg")),
        "output_tokens": _count((native.get("total_output_tokens") or {}).get("avg")),
    }
    window = {
        "kind": "native_profile_observation",
        "start": native.get("start_time"), "end": native.get("end_time"),
        "duration_seconds": (native.get("benchmark_duration") or {}).get("avg"),
        "clock": "native exported wall timestamp and benchmark duration",
    }
    stream = "--streaming" in _read(directory / "command.json")["argv"]
    specs = [
        ("e2e_ms", "request_latency", "ms", "last nonempty content response timestamp - request send timestamp; usage-only and DONE tails excluded"),
        ("request_throughput", "request_throughput", "requests/s", "valid request count / native observation duration"),
        ("output_token_throughput", "output_token_throughput", "tokens/s", "valid output token total / native observation duration"),
    ]
    if stream:
        specs.extend([
            ("ttft_ms", "time_to_first_token", "ms", "first content response timestamp - request send timestamp"),
            ("tpot_ms", "inter_token_latency", "ms", "(last content response - first content response)/(output sequence length - first chunk tokens); usage-only and DONE tails excluded"),
            ("itl_ms", "inter_chunk_latency", "ms", "pooled consecutive content-response event gaps; excludes usage-only and DONE chunks"),
        ])
    metrics = {}
    time_scales = {"ms": 1.0, "sec": 1000.0, "s": 1000.0, "ns": 0.000001, "us": 0.001}
    rate_units = {"requests/sec": "requests/s", "requests/s": "requests/s", "tokens/sec": "tokens/s", "tokens/s": "tokens/s"}
    for canonical, name, unit, definition in specs:
        summary = native.get(name)
        if not isinstance(summary, dict):
            continue
        native_unit = summary["unit"]
        if unit == "ms":
            if native_unit not in time_scales:
                raise ValueError(f"Unsupported native AIPerf time unit {native_unit!r}")
            scale = time_scales[native_unit]
        else:
            if rate_units.get(native_unit) != unit:
                raise ValueError(f"Unexpected native AIPerf rate unit {native_unit!r}")
            scale = 1.0
        item = _entry(
            summary.get("avg"), unit=unit, name=f"{name}.avg", native=summary,
            native_unit=native_unit, window=window, scale=scale,
            population="native valid request population; retain failed-request percentile behavior",
            definition=definition,
        )
        if item is not None:
            metrics[canonical] = item
    return {
        "tool": "aiperf", "counts": counts, "metrics": metrics, "stream": stream,
        "count_semantics": "request_count is successful valid requests; error_request_count or explicit error_summary gives failures; token totals from valid requests",
        "native_completion": {key: native.get(key) for key in ("was_cancelled", "is_complete", "incomplete_reason")},
        "unavailable": {key: "non_streaming_response" for key in ("ttft_ms", "tpot_ms", "itl_ms")} if not stream else {},
        "raw": {"native_report": str(path.resolve()), "schema_version": native.get("schema_version"),
                "request_records": str((path.parent / "profile_export.jsonl").resolve()),
                "parsed_raw_records": str((path.parent / "profile_export_raw.jsonl").resolve()),
                "error_summary": native.get("error_summary")},
    }


def normalize_vllm(directory: Path) -> dict:
    path = directory / "result.json"
    native = _read(path)
    succeeded, failed = _count(native["completed"]), _count(native["failed"])
    window = {"kind": "native_benchmark_duration", "duration_seconds": native["duration"]}
    specs = [
        ("ttft_ms", "mean_ttft_ms", "ms", "first SSE JSON with nonempty choices array - request start; role-only and empty-content frames qualify"),
        ("e2e_ms", "mean_e2el_ms", "ms", "last parsed content-or-usage timestamp - request start; DONE excluded"),
        ("tpot_ms", "mean_tpot_ms", "ms", "(native request latency - TTFT)/(output_tokens - 1); includes usage tail"),
        ("itl_ms", "mean_itl_ms", "ms", "pooled choices-bearing SSE message gaps; role-only and empty-content frames included; usage frames update preceding timestamp"),
        ("request_throughput", "request_throughput", "requests/s", "successful requests / native benchmark duration"),
        ("output_token_throughput", "output_throughput", "tokens/s", "successful output token total / native benchmark duration"),
    ]
    metrics = {}
    for canonical, name, unit, definition in specs:
        if name not in native:
            continue
        root = name.removeprefix("mean_")
        summary = {key: value for key, value in native.items() if key == name or key.endswith("_" + root)}
        item = _entry(
            native[name], unit=unit, name=name, native=summary, native_unit=unit,
            window=window, population="successful requests; ITL is pooled choices-bearing SSE message gaps",
            definition=definition, statistic="mean" if name.startswith("mean_") else "value",
        )
        if item is not None:
            metrics[canonical] = item
    return {
        "tool": "vllm", "counts": {
            "submitted": succeeded + failed, "succeeded": succeeded, "failed": failed,
            "input_tokens": _count(native["total_input_tokens"]),
            "output_tokens": _count(native["total_output_tokens"]),
        }, "metrics": metrics, "stream": True,
        "count_semantics": "native benchmark measurement requests only; readiness probe excluded; token totals from successful requests",
        "raw": {"native_report": str(path.resolve()),
                "request_records": str((directory / "request_outputs.json").resolve())},
    }


def normalize(tool: str, directory: Path) -> dict:
    return {"guidellm": normalize_guidellm, "aiperf": normalize_aiperf, "vllm": normalize_vllm}[tool](directory)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", required=True, choices=["guidellm", "aiperf", "vllm"])
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(normalize(args.tool, args.directory), indent=2) + "\n")


if __name__ == "__main__":
    main()
