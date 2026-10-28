"""Read paired native reports and formal facts without issuing HTTP requests."""
import argparse
import json
from pathlib import Path
import re
import statistics

from agentx_pair import canonical, save


def value(metrics, name, statistic="value"):
    metric = metrics.get(name, {})
    return metric.get("statistics", {}).get(statistic)


def official(directory):
    summary = json.loads((directory / "native/agentx.json").read_text())
    records = []
    for line in (directory / "native/agentx.jsonl").open():
        row = json.loads(line)
        meta, metrics = row["metadata"], row["metrics"]

        def scalar(name):
            return metrics.get(name, {}).get("value")

        path = [meta["source_outer_idx"]]
        if meta.get("source_inner_idx") is not None:
            path.append(meta["source_inner_idx"])
        records.append({"identity": canonical([meta["source_trace_id"], path]),
                        "source_trace_id": meta["source_trace_id"], "source_path": path,
                        "start_ns": meta["request_start_ns"], "end_ns": meta["request_end_ns"],
                        "phase": meta.get("phase_kind"), "usage_prompt_tokens": scalar("usage_prompt_tokens"),
                        "usage_completion_tokens": scalar("usage_completion_tokens"),
                        "ttft_ms": scalar("time_to_first_token"),
                        "content_latency_ms": scalar("request_latency"),
                        "token_normalized_itl_ms": scalar("inter_token_latency"),
                        "http_duration_ms": scalar("http_req_duration"), "native_metadata": meta})
    phase_log = [line.strip() for line in (directory / "native/logs/aiperf.log").open()
                 if "PhaseRecordsStats(" in line]
    phase_facts = []
    for line in phase_log:
        fields = {name: int(number) for name, number in re.findall(
            r"\b(start_ns|requests_end_ns|baseline_start_ns|baseline_end_ns|final_requests_completed|final_requests_cancelled)=(\d+)", line)}
        if "baseline_start_ns" in fields and "baseline_end_ns" in fields:
            fields["baseline_duration_s"] = (fields["baseline_end_ns"] - fields["baseline_start_ns"]) / 1e9
        if "start_ns" in fields and "requests_end_ns" in fields:
            fields["phase_request_window_s"] = (fields["requests_end_ns"] - fields["start_ns"]) / 1e9
        phase_facts.append(fields)
    duration = summary["benchmark_duration"]["avg"]
    throughput = summary["output_token_throughput"]["avg"]
    output = sum(row["usage_completion_tokens"] for row in records)
    return {"requests": records, "count": len(records), "input_tokens": sum(row["usage_prompt_tokens"] for row in records),
            "output_tokens": output, "native_output_token_throughput": throughput,
            "native_benchmark_duration_s": duration,
            "native_throughput_implied_denominator_s": output / throughput,
            "phase_records_log": phase_log, "phase_facts": phase_facts,
            "native_ttft_mean_ms": summary["time_to_first_token"]["avg"],
            "native_itl_mean_ms": summary["inter_token_latency"]["avg"],
            "native_content_latency_mean_ms": summary["request_latency"]["avg"],
            "payload_audit": json.loads((directory / "actual-payload-audit.json").read_text())}


def ours(directory):
    formal = json.loads((directory / "formal-facts.json").read_text())
    facts = formal["facts"]
    records = []
    for turn in facts["turn_records"]:
        meta, usage, metrics = turn["metadata"], turn["usage"], turn["metrics"]
        request = turn["measurements"]["request"]
        ttft_s = value(metrics, "ttft")
        records.append({"identity": canonical([meta["source_session_id"], meta["source_request_path"]]),
                        "source_trace_id": meta["source_session_id"], "source_path": meta["source_request_path"],
                        "start_ns": request["started_ns"], "end_ns": request["response_completed_ns"],
                        "last_output_ns": request["last_output_ns"], "first_output_ns": request["first_output_ns"],
                        "status": turn["status"], "phase": request["phase"], "usage_prompt_tokens": usage.get("prompt_tokens"),
                        "usage_completion_tokens": usage.get("completion_tokens"),
                        "ttft_ms": ttft_s * 1000 if ttft_s is not None else None,
                        "content_latency_ms": value(metrics, "time_to_last_output"),
                        "token_normalized_itl_ms": value(metrics, "tpot"),
                        "event_itl_mean_ms": value(metrics, "itl", "am"),
                        "response_drain_ms": value(metrics, "response_drain"),
                        "original_dependency": meta.get("causal"),
                        "source_think_time_s": meta.get("source_think_time_s"),
                        "measurements": turn["measurements"]})
    start = min(row["start_ns"] for row in records)
    end = max(row["last_output_ns"] for row in records)
    output = sum(row["usage_completion_tokens"] for row in records)
    windows = next(iter(facts["metric_windows"].values()))
    agentx = next((window for window in windows if window["window"]["window"] == "agentx_profiling"), None)
    overall_metrics = next(iter(facts["trial_overall_metrics"].values()))
    return {"run_id": formal["run_id"], "requests": records, "count": len(records),
            "input_tokens": sum(row["usage_prompt_tokens"] for row in records), "output_tokens": output,
            "diagnostic_request_content_span_s": (end - start) / 1e9,
            "diagnostic_request_content_span_tps": output / ((end - start) / 1e9),
            "native_workload_completion_tps": value(overall_metrics, "workload_completion"),
            "native_agentx_profiling": agentx, "native_scheduling": facts["trials"][0]["scheduling"],
            "native_windows": [window["window"] for window in windows],
            "ttft_mean_ms": statistics.mean(row["ttft_ms"] for row in records),
            "token_normalized_itl_mean_ms": statistics.mean(row["token_normalized_itl_ms"] for row in records),
            "content_latency_mean_ms": statistics.mean(row["content_latency_ms"] for row in records)}


def timeline(rows):
    ordered = sorted(rows, key=lambda row: row["start_ns"])
    first = ordered[0]["start_ns"]
    active = peak = 0
    for _, delta in sorted([(r["start_ns"], 1) for r in rows] + [(r["end_ns"], -1) for r in rows]):
        active += delta
        peak = max(peak, active)
    return {"peak_http_in_flight": peak, "order": [row["identity"] for row in ordered],
            "events": [{"identity": row["identity"], "start_relative_ms": (row["start_ns"] - first) / 1e6,
                        "http_duration_ms": (row["end_ns"] - row["start_ns"]) / 1e6,
                        "gap_after_previous_http_ms": ((row["start_ns"] - ordered[index - 1]["end_ns"]) / 1e6
                                                        if index else None)}
                       for index, row in enumerate(ordered)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args()
    root = args.results.resolve()
    report = {"scope": "original official native outputs vs perf-benchmark same-source formal ResultReader facts",
              "restrictions": ["sonnet explicitly selected; official CLI Weka default coding is outside this comparison",
                               "causally closed prefixes of three real graphs, not complete original graphs",
                               "20s replay is a diagnostic, not the official 900s scenario submission",
                               "native metric denominators and stop/drain/cancel policies are preserved",
                               "same-formula recomputation is a diagnostic, never a replacement native metric"], "pairs": []}
    for directory in sorted(root.glob("*-round-*")):
        match = re.fullmatch(r"(finite|replay)-round-(\d+)", directory.name)
        if not match or not all((directory / tool).exists() for tool in ("official", "ours")):
            continue
        a, b = official(directory / "official"), ours(directory / "ours")
        a["timeline"], b["timeline"] = timeline(a["requests"]), timeline(b["requests"])
        source_usage = {}
        for tool, result in (("official", a), ("ours", b)):
            for row in result["requests"]:
                source_usage.setdefault(row["identity"], {}).setdefault(tool, []).append(
                    [row["usage_prompt_tokens"], row["usage_completion_tokens"]])
        report["pairs"].append({"mode": match[1], "round": int(match[2]), "official": a, "ours": b,
                                "same_completed_source_order": a["timeline"]["order"] == b["timeline"]["order"],
                                "per_source_actual_usage": source_usage,
                                "all_common_source_usage_equal": all(
                                    len({tuple(v) for samples in tools.values() for v in samples}) == 1
                                    for tools in source_usage.values() if len(tools) == 2)})
    save(root / "comparison-analysis.json", report)
    print(json.dumps([{ "mode": p["mode"], "round": p["round"],
                       "count": [p[t]["count"] for t in ("official", "ours")],
                       "output_tokens": [p[t]["output_tokens"] for t in ("official", "ours")],
                       "same_order": p["same_completed_source_order"],
                       "same_usage": p["all_common_source_usage_equal"]} for p in report["pairs"]]))


if __name__ == "__main__":
    main()
