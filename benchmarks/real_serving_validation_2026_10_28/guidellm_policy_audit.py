"""Offline GuideLLM payload-policy audit; never sends an HTTP request."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SOURCE = Path("/Users/zcw/Desktop/workspace/guidellm-main")
INPUTS = REPO / ".scratch/real-serving-2026-10-28/inputs-thinking-off"


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def save(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def recorded(matrix: Path) -> None:
    report = json.loads((matrix / "report.json").read_text())
    rows = []
    for case in report["runs"]:
        if case["tool"] != "guidellm" or case["process_status"] != "completed":
            continue
        native = matrix / case["id"] / "benchmarks.json"
        benchmark = json.loads(native.read_text())["benchmarks"][0]
        expected = json.loads((INPUTS / f"{case['workload']}.json").read_text())
        expected_hashes = [sha(text) for text in expected]
        payloads = []
        for request in benchmark["requests"]["successful"]:
            # The native report stores the constructed arguments as JSON text.
            body = json.loads(request["request_args"])["body"]
            messages = body["messages"]
            if len(messages) != 1 or messages[0]["role"] != "user":
                raise ValueError("Unexpected GuideLLM message shape")
            content = messages[0]["content"]
            text = "".join(part["text"] for part in content if part["type"] == "text")
            payloads.append({"request_id": request["request_id"], "prompt_sha256": sha(text),
                             "matches_formal_prompt": sha(text) in expected_hashes,
                             "body_parameters": {key: value for key, value in body.items() if key != "messages"}})
        forced = any(item["body_parameters"].get("ignore_eos") is True for item in payloads)
        natural_verified = bool(payloads) and all(
            item["body_parameters"].get("ignore_eos") is False for item in payloads
        )
        continuous_stats_retained = bool(payloads) and all(
            item["body_parameters"].get("stream_options", {}).get("continuous_usage_stats") is True
            for item in payloads
        )
        rows.append({"case": case["id"], "native_report": str(native.resolve()),
                     "native_report_sha256": hashlib.sha256(native.read_bytes()).hexdigest(),
                     "native_measurement_status": case["measurement_status"],
                     "comparability_status": "non_equivalent_output_policy" if forced else "equivalent_natural_eos" if natural_verified else "indeterminate_output_policy",
                     "native_ignore_eos_false_verified": natural_verified,
                     "native_continuous_usage_stats_true_retained": continuous_stats_retained,
                     "expected_natural_eos": True, "observed_successful_payload_count": len(payloads),
                     "expected_request_count": len(expected), "payloads": payloads})
    result = {"scope": "Derived policy audit; original report.json/native reports and metrics are unchanged",
              "reason": "GuideLLM formatter turns dataset output_tokens_count into ignore_eos=true unless native extras override it",
              "minimal_native_override": {"extras": {"body": {"ignore_eos": False}}},
              "rows": rows}
    save(matrix / "comparability-audit.json", result)
    print(json.dumps({"matrix": str(matrix), "cases": len(rows),
                      "non_equivalent": sum(row["comparability_status"] == "non_equivalent_output_policy" for row in rows),
                      "native_ignore_eos_false_verified_cases": sum(row["native_ignore_eos_false_verified"] for row in rows),
                      "all_continuous_usage_stats_retained": all(row["native_continuous_usage_stats_true_retained"] for row in rows),
                      "all_observed_prompts_match": all(p["matches_formal_prompt"] for row in rows for p in row["payloads"])}))


def builder(output: Path) -> None:
    sys.path.insert(0, str(SOURCE / "src"))
    sys.path.insert(0, str(REPO / "benchmarks"))
    from cross_tool_runners.guidellm_aiperf import prepare_guidellm
    from guidellm.backends.openai.request_handlers import ChatCompletionsRequestHandler
    from guidellm.schemas import GenerationRequest, GenerationRequestArguments, UsageMetrics

    handler = ChatCompletionsRequestHandler()
    rows = []
    prepared = []
    for workload in ("random", "gsm8k"):
        texts = json.loads((INPUTS / f"{workload}.json").read_text())
        directory = output.parent / output.stem / workload
        argv = prepare_guidellm(
            directory, "http://100.113.93.11:30000/v1", REPO / ".scratch/real-serving-2026-10-28/tokenizer",
            texts[0], request_count=len(texts), completion_tokens=128, prompts=texts,
            model="Qwen3.5-4B", disable_thinking=True,
            env_root=REPO / ".scratch/real-serving-2026-10-28/env",
        )
        config_path = directory / "scenario.json"
        config = json.loads(config_path.read_text())
        corrected_extras = config["spec"]["backend"]["extras"]["body"]
        original_extras = {key: value for key, value in corrected_extras.items() if key != "ignore_eos"}
        prepared.append({"workload": workload, "configuration": str(config_path.resolve()),
                         "sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
                         "argv_not_executed": argv, "actual_adapter_extras": corrected_extras})
        for index, text in enumerate(texts):
            request = GenerationRequest(columns={"text_column": [text]}, output_metrics=UsageMetrics(text_tokens=128))
            original = handler.format(request, model="Qwen3.5-4B", stream=True, max_tokens=128,
                                      extras=GenerationRequestArguments(body=original_extras)).body
            corrected = handler.format(request, model="Qwen3.5-4B", stream=True, max_tokens=128,
                                       extras=GenerationRequestArguments(body=corrected_extras)).body
            changed = [key for key in original.keys() | corrected.keys() if original.get(key) != corrected.get(key)]
            passed = original.get("ignore_eos") is True and corrected.get("ignore_eos") is False and changed == ["ignore_eos"]
            rows.append({"workload": workload, "input_index": index, "prompt_sha256": sha(text),
                         "passed": passed, "changed_keys": changed,
                         "original_body": original, "corrected_body": corrected})
    files = [SOURCE / "src/guidellm/backends/openai/request_handlers.py", SOURCE / "src/guidellm/schemas/base/request.py",
             REPO / "benchmarks/cross_tool_runners/guidellm_aiperf.py"]
    result = {"scope": "Exact native formatter called offline; no HTTP/backend invocation",
              "build_order": "ChatCompletionsRequestHandler.format first sets ignore_eos=true from output_metrics.text_tokens; later model_combine(extras) deep-overwrites it with false",
              "source_files": {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in files},
              "actual_prepared_adapter_configurations": prepared,
              "all_passed": all(row["passed"] for row in rows), "rows": rows}
    save(output, result)
    print(json.dumps({"output": str(output), "native_builder_cases": len(rows), "all_passed": result["all_passed"]}))
    if not result["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("recorded", "builder"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    (recorded if args.action == "recorded" else builder)(args.path)
