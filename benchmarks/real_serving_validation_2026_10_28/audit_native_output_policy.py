"""Offline policy audit: actual AIPerf payloads, native vLLM/SGLang parameters."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
POLICY = ("max_tokens", "max_completion_tokens", "max_new_tokens", "ignore_eos",
          "min_tokens", "min_new_tokens", "min_completion_tokens", "min_length")
FORCING = ("ignore_eos", "min_tokens", "min_new_tokens", "min_completion_tokens", "min_length")
SOURCES = {
    "aiperf": ("src/aiperf/endpoints/openai_chat.py",
                Path("/Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/endpoints/openai_chat.py")),
    "vllm": ("vllm/benchmarks/lib/endpoint_request_func.py",
              Path("/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/lib/endpoint_request_func.py")),
    "sglang": ("python/sglang/benchmark/serving.py",
                ROOT / ".scratch/real-serving-2026-10-28/sglang-source/python/sglang/benchmark/serving.py"),
}


def digest(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", required=True, type=Path)
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = {"scope": "Offline request-policy audit; no new HTTP or benchmark requests",
              "matrix": str(args.matrix.resolve()), "rows": []}
    for tool in SOURCES:
        source_key, source = SOURCES[tool]
        directories = sorted(args.matrix.glob(f"r0*-*-c*-{tool}"))
        if len(directories) != 8:
            raise ValueError(f"expected eight completed original {tool} cases, got {len(directories)}")
        for directory in directories:
            command_path = directory / "command.json"
            command = json.loads(command_path.read_text())
            source_sha = digest(source.read_bytes())
            row = {"case": directory.name, "tool": tool, "command_sha256": digest(command_path.read_bytes()),
                   "builder_source": str(source), "builder_source_sha256": source_sha,
                   "source_matches_original_manifest": command["source_files"][source_key] == source_sha}
            if tool == "aiperf":
                raw_path = directory / "artifacts/profile_export_raw.jsonl"
                raw = [json.loads(line) for line in raw_path.read_text().splitlines() if line.strip()]
                payloads = [item["payload"] for item in raw]
                workload = directory.name.split("-")[1]
                frozen_path = args.inputs / f"{workload}.json"
                expected = json.loads(frozen_path.read_text())
                actual = []
                for payload in payloads:
                    messages = payload["messages"]
                    if len(messages) != 1 or messages[0]["role"] != "user" or not isinstance(messages[0]["content"], str):
                        raise ValueError("unexpected AIPerf message shape; cannot silently normalize prompts")
                    actual.append(messages[0]["content"])
                expected_hashes, actual_hashes = [digest(s) for s in expected], [digest(s) for s in actual]
                row.update(
                    evidence="actual native raw-export payloads", raw_sha256=digest(raw_path.read_bytes()),
                    payload_count=len(payloads), policy=[{k: p[k] for k in POLICY if k in p} for p in payloads],
                    forcing_fields_present=sorted({k for p in payloads for k in FORCING if k in p}),
                    all_max_completion_128=all(p.get("max_completion_tokens") == 128 for p in payloads),
                    frozen_inputs_sha256=digest(frozen_path.read_bytes()),
                    expected_prompt_hashes=expected_hashes, actual_prompt_hashes=actual_hashes,
                    prompt_hash_multiset_matches=Counter(expected_hashes) == Counter(actual_hashes),
                    raw_export_order_matches_input=expected_hashes == actual_hashes,
                    unexpected_prompt_hash_counts=dict(Counter(actual_hashes) - Counter(expected_hashes)),
                    missing_prompt_hash_counts=dict(Counter(expected_hashes) - Counter(actual_hashes)),
                )
            elif tool == "vllm":
                parameters = command["parameters"]
                row.update(evidence="recorded native benchmark parameters plus unchanged builder source",
                           ignore_eos=parameters["ignore_eos"],
                           extra_body=parameters["extra_body"],
                           forcing_fields_in_extra=sorted(set(FORCING).intersection(parameters["extra_body"])),
                           completion_tokens_limit=command["completion_tokens_limit"])
            else:
                native = command["native_cli_argv"]
                extra = json.loads(native[native.index("--extra-request-body") + 1])
                fixture = [json.loads(line) for line in (directory / "fixture.jsonl").read_text().splitlines()]
                row.update(evidence="recorded native CLI/fixtures plus unchanged builder source",
                           disable_ignore_eos="--disable-ignore-eos" in native, extra_request_body=extra,
                           forcing_fields_in_extra=sorted(set(FORCING).intersection(extra)),
                           fixture_policy=[{k: p[k] for k in POLICY if k in p} for p in fixture])
            report["rows"].append(row)
    with args.output.open("x") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps({"output": str(args.output), "cases": len(report["rows"]),
                      "all_builder_sources_match": all(r["source_matches_original_manifest"] for r in report["rows"]),
                      "aiperf_payloads": sum(r.get("payload_count", 0) for r in report["rows"]),
                      "aiperf_prompts_match": all(r.get("prompt_hash_multiset_matches", True) for r in report["rows"])}))


if __name__ == "__main__":
    main()
