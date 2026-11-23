"""Prepare bounded, unmodified-source AgentX prefixes and both tools' configs.

This is a diagnostic comparison, not an official AgentX scenario submission.
Preparation never contacts the inference service. Runtime commands are saved
only after the original official algorithms and our prepared payloads agree.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pyarrow.parquet as parquet
import yaml

from perf_benchmark.corpus.trace_prepare import prepare_trace

ROOT = Path(__file__).resolve().parents[2]
OFFICIAL = Path("/Users/zcw/Downloads/agentx-official-2026-10-27")
REVISION = "0f885254c30522e58b601848ca70d5bed1662694"
SOURCE_REVISION = "8fecd2fc56694469f758f0afbbb6335ad3043740"
PREFIXES = {"7ff48bb238572dba164f441fc274d0cb6e52": 1,
            "f4a11271bc987f3bd3fb20feecf820eca4b1": 4,
            "61c4d4d16f2ff84b31dc5970560c55d07dc7": 1}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_yaml(path, value):
    Path(path).write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding="utf-8")


def official_environment(harness):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(harness / "src")
    # This release's offline resolver treats absolute tokenizer paths as Hub
    # IDs. Its normal public loader accepts the same fully local directory.
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
        env.pop(key, None)
    env["AIPERF_DATASET_WEKA_PARALLEL_WORKERS"] = "1"
    env["TOKENIZERS_PARALLELISM"] = "false"
    return env


def run_saved(command, output, *, env=None, timeout=300):
    with Path(output).open("w", encoding="utf-8") as stream:
        process = subprocess.run(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
    if process.returncode:
        raise RuntimeError(f"command failed ({process.returncode}); see {output}")


def ours_configuration(prepared, directory, args, *, replay=False):
    scheduler = {"plugin": "trace-causal", "settings": {
        "max_active_sessions": 1, "max_concurrency": 1, "max_pending_requests": 64, "time_scale": 1}}
    if replay:
        scheduler = {"plugin": "agentx-replay", "settings": {
            "max_active_graphs": 1, "max_concurrency": 1, "max_pending_requests": 64,
            "duration_s": args.duration, "time_scale": 1,
            "trajectory_start_min_ratio": 0, "trajectory_start_max_ratio": 0,
            "cache_warmup_requests_per_lane": 0, "warmup_timeout_s": 120}}
    return {"name": "agentx-prefix-" + ("replay" if replay else "finite"), "seed": 42,
            "logging": {"level": "WARNING", "stream": "stderr"},
            "hooks": {"events": {"trial.before_start": [{"hook": "request-parameters", "settings": {
                "parameters": {"temperature": 0, "chat_template_kwargs": {"enable_thinking": False}},
            }}]}}, "pipeline": {
                "loader": {"plugin": "hf-datasets", "settings": {
                    "dataset": "parquet", "data_files": str(prepared / "data.parquet"),
                    "split": "train", "batch_rows": 8}},
                "normalization": {"plugin": "agentx", "settings": {}},
                "selector": {"plugin": "trace-causal", "settings": {}},
                "executor": {"plugin": "openai-chat", "settings": {
                    "base_url": args.base_url, "model": args.model, "stream": True,
                    "timeout_seconds": 180, "connection_scope": "trial"}},
                "scheduler": scheduler, "metrics": {"plugin": "standard", "settings": {}},
                "saver": {"plugin": "sqlite", "settings": {"path": str(directory / "ours.sqlite")}},
                "exporter": {}}}


def official_configuration(input_dir, directory, args, *, replay=False):
    phase = {"name": "profiling", "type": "concurrency", "requests": 6, "concurrency": 1}
    if replay:
        phase = {"name": "profiling", "type": "concurrency", "timing_mode": "agentic_replay",
                 "duration": args.duration, "concurrency": 1,
                 "trajectory_start_min_ratio": 0, "trajectory_start_max_ratio": 0}
    return {"schema_version": "2.0", "random_seed": 42, "benchmark": {
        "models": [args.model], "endpoint": {
            "urls": [args.base_url], "type": "chat", "streaming": True,
            "use_legacy_max_tokens": True, "use_server_token_count": True,
            "wait_for_model_timeout": 0, "timeout": 180,
            "extra": {"ignore_eos": True, "temperature": 0,
                      "chat_template_kwargs": {"enable_thinking": False}}},
        "datasets": [{"name": "default", "type": "file", "format": "weka_trace",
                      "path": str(input_dir), "sampling": "sequential", "prompts": {"corpus": "sonnet"}}],
        "phases": [phase], "tokenizer": {"name": str(args.tokenizer), "trust_remote_code": False},
        "runtime": {"ui": "simple", "workers": 1, "record_processors": 1},
        "gpu_telemetry": {"enabled": False},
        "artifacts": {"dir": str(directory / "official"), "prefix": "agentx",
                      "raw": True, "records": ["jsonl"], "summary": ["json"]}}}


def prepare(args):
    args.output = args.output.resolve()
    args.tokenizer = args.tokenizer.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    harness = OFFICIAL / "reference-harness-1.0.7"
    python = OFFICIAL / "reference-venv/bin/python"
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=harness, text=True).strip()
    dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=harness, text=True)
    if revision != REVISION or dirty:
        raise ValueError("official checkout must be clean and at the fixed AgentX 1.0.7 revision")
    original = OFFICIAL / "256k/traces.jsonl"
    selected, facts = {}, []
    with original.open() as stream:
        for root_index, line in enumerate(stream):
            row = json.loads(line)
            if row["id"] not in PREFIXES:
                continue
            count = PREFIXES[row["id"]]
            prefix = row["requests"][:count]
            if any(node["type"] not in {"n", "s"} or node["in"] + node["out"] > 30000 for node in prefix):
                raise ValueError("selected original prefix violates its frozen bounds")
            selected[row["id"]] = {**row, "requests": prefix}
            facts.append({"root_id": row["id"], "original_root_index": root_index,
                          "original_request_count": len(row["requests"]), "selected_request_indices": list(range(count)),
                          "original_root_sha256": hashlib.sha256(canonical(row).encode()).hexdigest(),
                          "selected_request_sha256": [hashlib.sha256(canonical(node).encode()).hexdigest() for node in prefix],
                          "requests": [{key: node.get(key) for key in ("type", "in", "out", "t", "think_time", "api_time")} for node in prefix]})
    if set(selected) != set(PREFIXES):
        raise ValueError("selected source roots are missing")
    source = args.output / "source-prefixes.jsonl"
    source.write_text("\n".join(canonical(selected[key]) for key in PREFIXES) + "\n", encoding="utf-8")
    input_dir = args.output / "official-input"
    input_dir.mkdir()
    for index, key in enumerate(PREFIXES):
        save(input_dir / f"{index:02d}.json", selected[key])
    corpus = harness / "src/aiperf/dataset/generator/assets/shakespeare.txt"
    recipe = {"source": "agentx", "mode": "causal", "input": str(source),
              "source_uri": "https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126-256k",
              "source_revision": SOURCE_REVISION, "root_interval_s": 1e-9,
              "seed": 42, "text_corpus": str(corpus),
              "model": {"path": str(args.tokenizer), "context_tokens": 32768}}
    recipe_path = args.output / "prepare.yaml"
    write_yaml(recipe_path, recipe)
    prepare_trace(recipe, args.output, args.output / "prepared")
    reference_runner = ROOT / ".scratch/agentx-official-comparison-2026-10-27/run_official_reference.py"
    reference = args.output / "official-reference"
    command = [str(python), str(reference_runner), "--harness", str(harness), "--input", str(source),
               "--tokenizer", str(args.tokenizer), "--output", str(reference), "--seed", "42"]
    run_saved(command, args.output / "official-reference.log", env=official_environment(harness))
    spec = importlib.util.spec_from_file_location("agentx_existing_parity", ROOT / "benchmarks/agentx_reconstruction_parity.py")
    parity = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parity)
    catalog = parity.build_reference(recipe_path, reference, args.output / "reference-catalog.json")
    verification = parity.verify_prepared(args.output / "prepared", catalog)
    save(args.output / "payload-verification.json", verification)
    rows = parquet.read_table(args.output / "prepared/data.parquet").to_pylist()
    graph_facts = [{"turn_id": row["turn_id"], "session_id": row["session_id"],
                    "input_tokens": row["input_tokens"], "output_tokens": row["requested_output_tokens"],
                    "causal": json.loads(row["causal_json"]),
                    "source_request_path": json.loads(row["metadata_json"])["source_request_path"]} for row in rows]
    manifest = {"scope": "three causally closed original root prefixes without parallel branches; not complete original traces or official scenario submission",
                "source": str(original), "source_sha256": digest(original), "source_revision": SOURCE_REVISION,
                "prefixes": facts, "prefix_file_sha256": digest(source), "official_revision": revision,
                "official_checkout_clean": True, "official_python": str(python),
                "reference_runner": str(reference_runner), "reference_runner_sha256": digest(reference_runner),
                "corpus_sha256": digest(corpus), "seed": 42, "context_tokens": 32768,
                "thinking": False, "temperature": 0, "ignore_eos": True, "cache": "disabled_at_server",
                "finite_requests": 6, "profile_duration_s": args.duration, "profile_lanes": 1,
                "actual_http_cap": 1, "max_sessions_per_graph": 1, "synthetic_root_spacing_ns": 1,
                "policy_control": "one whole graph active at a time and no branch parallelism; only original completion dependencies and think times",
                "trajectory_start_ratio": [0, 0], "extra_cache_pressure_warmup_requests": 0,
                "cache_bust_markers": False, "payload_verification": verification, "graph_facts": graph_facts,
                "runtime_inference": "not_started", "round_order": [["official", "ours"], ["ours", "official"]]}
    for mode in ("finite", "replay"):
        for index, order in enumerate(manifest["round_order"], 1):
            directory = args.output / f"{mode}-round-{index}"
            directory.mkdir()
            write_yaml(directory / "ours.yaml", ours_configuration(args.output / "prepared", directory, args, replay=mode == "replay"))
            write_yaml(directory / "official.yaml", official_configuration(input_dir, directory, args, replay=mode == "replay"))
    save(args.output / "manifest.json", manifest)
    oracle = Path(__file__).with_name("agentx_official_runtime_oracle.py")
    run_saved([str(python), str(oracle), "--harness", str(harness), "--reference", str(reference),
               "--output", str(args.output / "official-runtime-oracle-model-matched.json"), "--model", args.model],
              args.output / "official-runtime-oracle.log", env=official_environment(harness))
    run_saved([sys.executable, str(Path(__file__).with_name("agentx_ours_runtime_oracle.py")),
               "--prepared", str(args.output)], args.output / "runtime-and-formula-verification.log")
    print(json.dumps({"output": str(args.output), "requests": len(rows), "payload_verification": verification["passed"]}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", default="Qwen3.5-4B")
    parser.add_argument("--duration", type=float, default=20)
    args = parser.parse_args()
    prepare(args)


if __name__ == "__main__":
    main()
