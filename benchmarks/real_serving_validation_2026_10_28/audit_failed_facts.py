"""Audit saved real failures with standard-library calculations, without metric code."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path


def audit(source, output):
    data = json.loads(source.read_text())
    output.mkdir(parents=True, exist_ok=False)
    report = {"source": str(source.resolve()), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "method": "independent checks against saved facts and documented cohorts; native values unchanged",
              "rows": [], "excluded": [], "checks": [], "findings": []}

    def check(name, actual, expected):
        passed = (math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-12)
                  if type(actual) in (int, float) and type(expected) in (int, float) else actual == expected)
        report["checks"].append({"name": name, "passed": passed, "actual": actual, "expected": expected})

    def unavailable(prefix, metric, reason):
        check(prefix + ".availability", metric["availability"], "unavailable")
        check(prefix + ".reason", metric["unavailable_reason"], reason)
        check(prefix + ".statistics_not_zero_filled", all(value is None for value in metric["statistics"].values()), True)

    for row in data["rows"]:
        if row.get("status") != "failed":
            continue
        facts = row.get("facts", {})
        if not facts.get("attempt_records"):
            report["excluded"].append({"plugin": row["plugin"], "reason": "no executed Attempt export; not treated as an HTTP failure"})
            continue
        turns, attempts = facts["turn_records"], facts["attempt_records"]
        prefix = row["plugin"]
        by_turn = {turn["turn_id"]: turn for turn in turns}
        check(prefix + ".turn_identity_unique", len(by_turn), len(turns))
        check(prefix + ".one_attempt_per_turn", len(attempts), len(turns))
        check(prefix + ".run_failed", row["run_status"], "failed")
        report["rows"].append({"plugin": prefix, "run_id": row["run_id"], "attempt_count": len(attempts),
                               "observed_http_statuses": sorted({a["measurements"]["http_status"] for a in attempts}),
                               "observed_usages": [a["usage"] for a in attempts]})
        for number, attempt in enumerate(attempts):
            turn = by_turn[attempt["turn_id"]]
            label = prefix + f".attempt-{number}"
            check(label + ".failed", attempt["status"], "failed")
            check(label + ".final_turn_status", turn["status"], attempt["status"])
            check(label + ".final_turn_usage_preserved", turn["usage"], attempt["usage"])
            request = attempt["measurements"]
            check(label + ".final_turn_request_facts_preserved", turn["measurements"]["request"], request)
            if request["http_status"] == 400:
                check(label + ".error_origin", attempt["error_origin"], "service")
                check(label + ".usage_not_invented", attempt["usage"], {})
                check(label + ".first_output_unknown", request["first_output_ns"], None)
                check(label + ".last_output_unknown", request["last_output_ns"], None)
            for kind, entity in (("attempt", attempt), ("turn", turn)):
                metrics = entity["metrics"]
                path = label + "." + kind
                for name, usage_key in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
                    if usage_key in attempt["usage"]:
                        check(path + "." + name + ".value", metrics[name]["statistics"]["value"], attempt["usage"][usage_key])
                        check(path + "." + name + ".availability", metrics[name]["availability"], "available")
                    else:
                        unavailable(path + "." + name, metrics[name], "usage_not_reported")
                e2e = (request["response_completed_ns"] - request["started_ns"]) / 1e9
                check(path + ".e2e", metrics["e2e"]["statistics"]["value"], e2e)
                check(path + ".e2e.unit", metrics["e2e"]["unit"], "s")
                if request["response_mode"] == "non_stream":
                    for name in ("ttft", "tpot", "prefill_throughput", "decode_throughput"):
                        unavailable(path + "." + name, metrics[name], "non_streaming_response")
                elif request["output_event_count"] == 0:
                    for name, reason in (("ttft", "no_output_events"), ("prefill_throughput", "no_output_events"),
                                         ("tpot", "insufficient_output_events"), ("decode_throughput", "insufficient_output_events")):
                        unavailable(path + "." + name, metrics[name], reason)
                elif request["output_kind"] == "non_text":
                    for name in ("tpot", "prefill_throughput", "decode_throughput"):
                        unavailable(path + "." + name, metrics[name], "non_text_output")
                    ttft = (request["first_output_ns"] - request["started_ns"]) / 1e9
                    check(path + ".output_event_ttft", metrics["ttft"]["statistics"]["value"], ttft)
                    check(path + ".output_event_ttft.source", metrics["ttft"]["source"], "protocol_output_event")
                if kind == "turn" and request["response_mode"] == "stream" and request["output_event_count"] > 1:
                    mean = (request["last_output_ns"] - request["first_output_ns"]) / 1e6 / (request["output_event_count"] - 1)
                    check(path + ".itl_event_gap_mean", metrics["itl"]["statistics"]["am"], mean)
        for trial in facts["trials"]:
            trial_id = trial["trial_id"]
            cohort = [turn for turn in turns if turn["trial_id"] == trial_id]
            statuses = Counter(turn["status"] for turn in cohort)
            metrics = facts["trial_overall_metrics"][trial_id]

            def scalar(name):
                return metrics[name]["statistics"]["value"]

            label = prefix + ".trial"
            check(label + ".admitted", scalar("admitted"), len(cohort))
            for status in ("succeeded", "failed", "cancelled"):
                check(label + "." + status, scalar(status), statuses[status])
            check(label + ".partition", sum(scalar(name) for name in ("succeeded", "failed", "cancelled")), scalar("admitted"))
            check(label + ".success_rate", scalar("success_rate"), statuses["succeeded"] / len(cohort))
            check(label + ".cancellation_rate", scalar("cancellation_rate"), statuses["cancelled"] / len(cohort))
            duration = scalar("window_duration")
            check(label + ".duration_positive", duration > 0, True)
            check(label + ".workload_success_rps", scalar("workload_rps"), statuses["succeeded"] / duration)
            check(label + ".terminal_completed_rps", scalar("completed_rps"), len(cohort) / duration)
            if statuses["succeeded"] == 0:
                for name in ("total_prompt_tokens", "total_completion_tokens", "total_cached_tokens"):
                    check(label + "." + name + ".empty_success_sum", scalar(name), 0)
                for name in ("ttft", "tpot", "e2e", "itl"):
                    check(label + "." + name + ".n", metrics[name]["statistics"]["n"], 0)
                    check(label + "." + name + ".am", metrics[name]["statistics"]["am"], None)
                    check(label + "." + name + ".am.availability", metrics[name]["statistic_metadata"]["am"]["availability"], "unavailable")
                for name in ("mean_input_tokens", "mean_output_tokens"):
                    metadata = metrics[name]["statistic_metadata"]["value"]
                    if scalar(name) is not None or metadata["availability"] != "unavailable":
                        report["findings"].append({"plugin": prefix, "run_id": row["run_id"], "metric": name,
                            "native_value": scalar(name), "native_metadata": metadata,
                            "expected": {"value": None, "availability": "unavailable", "reason": "no_samples"},
                            "reason": "No successful request-start sample exists; its mean has no denominator. Empty sums remain zero."})
    report["fact_checks_passed"] = all(item["passed"] for item in report["checks"])
    report["status"] = "failed_fact_checks" if not report["fact_checks_passed"] else "findings" if report["findings"] else "passed"
    report["limitations"] = [
        "No nonzero cancellation or mixed success/failure population was observed in these four failed Runs.",
        "Rate arithmetic uses the formal window_duration; raw window endpoints were not independently reloaded.",
        "Only an event-span ITL mean is checked. Individual intervals, ITL std and quantiles cannot be restored.",
        "Responses incomplete_details.reason was not retained; budget exhaustion remains a hypothesis.",
        "Distribution am availability is checked per statistic; top-level availability includes count statistics.",
    ]
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"status": report["status"], "fact_checks": len(report["checks"]),
                      "fact_checks_passed": report["fact_checks_passed"], "mean_findings": len(report["findings"]), "rows": len(report["rows"])}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    audit(args.evidence, args.output)
