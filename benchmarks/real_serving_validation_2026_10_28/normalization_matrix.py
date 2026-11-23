"""Prepare and run the registered normalization catalog against a real service.

Preparation is explicitly offline and never claims inference success. Run mode
executes saved Run YAMLs sequentially and reads outcomes through ResultReader.
Raw source samples remain offline inputs; persisted benchmark facts contain no
request or response bodies. Use a fresh output directory for each invocation.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import time
import traceback
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml
import pyarrow.parquet as parquet

from perf_benchmark.app.config import load_config
from perf_benchmark.app.main import execute_config
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry
from perf_benchmark.pipeline.preparation.datasets import LoaderHost
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from perf_benchmark.plugins.saver.sqlite.schema import ARTIFACT_SCHEMA_VERSION, MEASUREMENT_CONTRACT
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.events import EventDispatcher

ROOT = Path(__file__).resolve().parents[2]
PREPARED = {"agentx", "azure-2024", "burstgpt", "mooncake", "qwen-bailian", "servegen"}
TOOLS = {"bfcl", "hermes_fc", "nemotron_agentic", "toolace", "toucan"}
SPECIAL_SETTINGS = {
    "bfcl": {"subset": "simple"},
    "bigcodebench": {"split": "v0.1.4"},
    "hotpot_qa": {"config": "distractor", "split": "validation", "max_context_chars": 8000},
    "instructcoder": {"limit": 200},
    "livecodebench": {"version_tag": "release_v1", "limit": 100},
    "longbench_v1": {"output_tokens": 64},
    "longbench_v2": {"max_context_chars": 200000, "truncate_chars": 8000},
    "longwriter": {"split": "train", "max_rows": 2},
    "mbpp": {"config": "sanitized"},
    "mmlu_pro": {"split": "test"},
    "multihop_rag": {"config": "MultiHopRAG", "max_evidence_chars": 4000},
    "sharegpt": {"multi_turn": True, "live_continuation": False},
    "swebench_verified": {"max_chars": 4000},
    "terminalbench_traj": {"max_isl": 20000},
    "toucan": {"config": "SFT", "max_isl": 16000, "max_rows": 16},
    "wildbench": {"config": "v2"},
}


def save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fingerprint(path: Path) -> dict:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while part := stream.read(1024 * 1024):
            digest.update(part)
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def definition(plugin: str, archive: Path, tokenizer: Path) -> dict:
    directory = archive / plugin.replace("-", "_")
    settings = dict(SPECIAL_SETTINGS.get(plugin, {}))
    if plugin in PREPARED:
        data_file, builder = directory / "data.parquet", "parquet"
    elif plugin == "gsm8k":
        data_file, builder = directory / "test-00000-of-00001.parquet", "parquet"
        settings["tokenizer_path"] = str(tokenizer)
    else:
        data_file, builder = directory / "sample.jsonl", "json"
        settings["tokenizer_path"] = str(tokenizer)
    executor = {"embedding": "openai-embeddings", "rerank": "rerank", "openai-responses": "openai-responses"}.get(
        plugin, "openai-completions" if plugin in PREPARED - {"agentx"} else "openai-chat"
    )
    return {"plugin": plugin, "directory": directory, "data_file": data_file,
            "builder": builder, "settings": settings, "executor": executor,
            "capabilities": [executor, *( ["tools"] if plugin in TOOLS else [])]}


def select_context(item: dict, output: Path, context_tokens: int) -> tuple[dict, dict]:
    """Select original rows; never truncate bodies or rewrite token targets."""
    plugin = item["plugin"]
    if plugin not in {"agentx", "tracelab"}:
        return item, {"rule": "first complete Session selected by scheduler; original source unchanged"}
    if plugin == "tracelab":
        rows = [json.loads(line) for line in item["data_file"].read_text().splitlines() if line.strip()]
        eligible = [(i, row) for i, row in enumerate(rows)
                    if row["input_tokens_total"] <= context_tokens - 512
                    and row["input_tokens_total"] + row["output_tokens"] + 128 <= context_tokens]
        if not eligible:
            raise ValueError("no archived TraceLab row fits the configured service context")
        index, row = eligible[0]
        selected = output / "selected-source.jsonl"
        selected.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
        return {**item, "data_file": selected}, {
            "rule": "first original row with input <= context-512 and input+requested_output+128 <= context",
            "context_tokens": context_tokens, "selected_original_indices": [index],
            "selected_input_tokens": row["input_tokens_total"], "selected_output_tokens": row["output_tokens"],
            "original_first_input_tokens": rows[0]["input_tokens_total"],
            "original_first_output_tokens": rows[0]["output_tokens"],
            "body_or_token_target_changed": False,
        }
    table = parquet.read_table(item["data_file"])
    rows = table.to_pylist()
    groups = {}
    for index, row in enumerate(rows):
        groups.setdefault(json.loads(row["causal_json"])["graph_id"], []).append(index)
    facts = [{"graph_id": graph_id, "rows": len(indices),
              "maximum_input_plus_output": max(rows[i]["input_tokens"] + rows[i]["requested_output_tokens"] for i in indices),
              "fits_context": all(rows[i]["input_tokens"] <= context_tokens - 512
                                  and rows[i]["input_tokens"] + rows[i]["requested_output_tokens"] + 128 <= context_tokens
                                  for i in indices)} for graph_id, indices in groups.items()]
    for fact in facts:
        if fact["fits_context"]:
            indices = groups[fact["graph_id"]]
            selected = output / "selected-source.parquet"
            parquet.write_table(table.take(indices), selected)
            return {**item, "data_file": selected}, {
                "rule": "first complete original graph whose every request fits context with 128-token margin",
                "context_tokens": context_tokens, "graph_facts": facts,
                "selected_original_indices": indices, "body_or_token_target_changed": False,
            }
    roots = [(index, row) for index, row in enumerate(rows)
             if not json.loads(row["causal_json"])["dependencies"]
             and row["input_tokens"] + row["requested_output_tokens"] + 128 <= context_tokens]
    selection = {"rule": "no complete original graph fits context; optional root request is protocol diagnostic only",
                 "context_tokens": context_tokens, "graph_facts": facts, "complete_graph_supported": False,
                 "body_or_token_target_changed": False}
    if roots:
        index, row = roots[0]
        selected = output / "diagnostic-root-source.parquet"
        parquet.write_table(table.take([index]), selected)
        selection.update(diagnostic_original_indices=[index], diagnostic_input_tokens=row["input_tokens"],
                         diagnostic_output_tokens=row["requested_output_tokens"])
        return {**item, "data_file": selected}, selection
    raise ValueError("no complete AgentX graph or root request fits the configured service context")


async def offline_check(item: dict, output: Path) -> dict:
    registry = create_registry()
    run = Run(name="normalization-preflight-" + item["plugin"])
    events = EventDispatcher(run, HookRegistry(), {}, HookContext(run.id, run.name, output))
    payloads, cancellation = BlobStore(), CancellationToken()
    source = normalized = None
    try:
        loader = registry.bind("loader", "hf-datasets", {
            "dataset": item["builder"], "data_files": str(item["data_file"]),
            "split": "train", "batch_rows": 8,
            "cache_dir": str(output / "loader-cache"),
        })
        normalization = registry.bind("normalization", item["plugin"], item["settings"])
        source = await LoaderHost(loader.plugin, events=events).open(LoaderContext(ROOT, cancellation))
        normalized = NormalizationHost(normalization.plugin, payloads=payloads, events=events).transform(
            source, NormalizationContext(ROOT, cancellation, seed=42, tool_content="send")
        )
        async for batch in normalized:
            rows = batch.to_pylist()
            if not rows:
                continue
            return {"status": "prepared_only", "first_batch_turns": len(rows),
                    "input_kinds": sorted({row["input_kind"] for row in rows}),
                    "estimated_input_tokens": [row["estimated_input_tokens"] for row in rows],
                    "requested_output_tokens": [row["requested_output_tokens"] for row in rows],
                    "has_causal_graph": any(row.get("causal") is not None for row in rows),
                    "inference_verified": False}
        raise ValueError("normalization emitted no turns")
    finally:
        if normalized is not None:
            await normalized.aclose()
        if source is not None:
            await source.close()
        payloads.close()
        await events.close()


def config(item: dict, output: Path, base_url: str, model: str, max_tokens: int) -> dict:
    plugin = item["plugin"]
    executor_settings = {"base_url": base_url, "model": model, "timeout_seconds": 180}
    hooks = {}
    if item["executor"] == "openai-responses":
        executor_settings.update(stream=True, connection_scope="trial")
        hooks = {"events": {"trial.before_start": [
            {"hook": "request-parameters", "settings": {"parameters": {"max_output_tokens": max_tokens}}},
        ]}}
    elif item["executor"] not in {"openai-embeddings", "rerank"}:
        executor_settings.update(stream=True, max_tokens=max_tokens, connection_scope="trial")
    selector = {"plugin": "all", "settings": {}}
    scheduler = {"plugin": "session-closed-loop", "settings": {
        "max_active_sessions": 1, "max_concurrency": 1,
        "stop": {"session_count": 1}, "on_exhausted": "error",
    }}
    if plugin == "agentx":
        selector = {"plugin": "trace-causal", "settings": {"max_graphs": 1}}
        scheduler = {"plugin": "trace-causal", "settings": {
            "max_active_sessions": 1, "max_concurrency": 1, "max_pending_requests": 64,
            "time_scale": 1000,
        }}
    elif plugin in PREPARED:
        selector = {"plugin": "trace-timeline", "settings": {"limit": 1}}
        scheduler = {"plugin": "trace-timeline", "settings": {
            "max_concurrency": 1, "max_pending_requests": 1, "time_scale": 1,
        }}
    return {"name": "real-normalization-" + plugin, "seed": 42, "hooks": hooks,
            "logging": {"level": "WARNING", "stream": "stderr"},
            "pipeline": {
                "loader": {"plugin": "hf-datasets", "settings": {
                    "dataset": item["builder"], "data_files": str(item["data_file"]),
                    "split": "train", "batch_rows": 8,
                    "cache_dir": str(output / "loader-cache"),
                }},
                "normalization": {"plugin": plugin, "settings": item["settings"]},
                "selector": selector, "executor": {"plugin": item["executor"], "settings": executor_settings},
                "scheduler": scheduler, "metrics": {"plugin": "standard", "settings": {}},
                "saver": {"plugin": "sqlite", "settings": {"path": str(output / "result.sqlite")}},
                "exporter": {},
            }}


async def prepare(args) -> None:
    args.output.mkdir(parents=True, exist_ok=False)
    registry = create_registry()
    historical = json.loads((args.archive / "_backfill_matrix.json").read_text())
    source_verification = json.loads(Path(__file__).with_name("normalization_sources.json").read_text())["rows"]
    origins = {row["plugin"].replace("_", "-") if row["plugin"] in {
        "azure_2024", "qwen_bailian", "openai_messages", "openai_responses"
    } else row["plugin"]: row for row in historical["rows"]}
    manifest = {"commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                "captured_unix_ns": time.time_ns(),
                "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
                "measurement_contract": MEASUREMENT_CONTRACT,
                "purpose": "normalization transport compatibility; not a capacity benchmark or task-quality evaluation",
                "engine": args.engine, "base_url": args.base_url, "model": args.model,
                "tokenizer": str(args.tokenizer), "tool_content": "send",
                "context_tokens": args.context_tokens,
                "output_policy": "executor cap for text datasets; prepared and declared request targets preserved",
                "rows": []}
    from perf_benchmark import _native
    manifest["source_snapshot"] = {
        "native_extension": fingerprint(Path(_native.__file__)),
        "sources": [fingerprint(ROOT / name) for name in (
            "perf_benchmark/core/models.py", "perf_benchmark/plugins/saver/sqlite/schema.py",
            "perf_benchmark/plugins/metrics/standard/formulas.py",
            "perf_benchmark/plugins/metrics/standard/agentx.py",
            "perf_benchmark/plugins/executor/openai_chat/rust/src/decoder.rs",
            "perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs",
        )],
        "working_tree_diff": subprocess.check_output(["git", "diff"], cwd=ROOT, text=True),
    }
    save(args.output / "manifest.json", manifest)
    for plugin in registry.names("normalization"):
        if args.only and plugin not in args.only:
            continue
        item = definition(plugin, args.archive, args.tokenizer)
        directory = args.output / plugin
        directory.mkdir()
        row = {"plugin": plugin, "required_capabilities": item["capabilities"],
               "source_kind": "real_archived_dataset" if plugin not in PREPARED else "prepared_from_official_trace",
               "historical_source_record": origins.get(plugin), "inference_verified": False}
        try:
            owning_source = ROOT / "perf_benchmark/plugins/normalization" / plugin.replace("-", "_") / "__init__.py"
            row["owning_source"] = fingerprint(owning_source)
            row["owning_source_diff"] = subprocess.check_output(
                ["git", "diff", "--", str(owning_source)], cwd=ROOT, text=True,
            )
            row["input"] = fingerprint(item["data_file"])
            if plugin in source_verification:
                proof = source_verification[plugin]
                if row["input"]["sha256"] != proof["archive_sha256"]:
                    raise ValueError("archive changed since source verification")
                row["source_verification"] = proof
            item, row["source_selection"] = await asyncio.to_thread(select_context, item, directory, args.context_tokens)
            if row["source_selection"].get("complete_graph_supported") is False:
                row["validation_scope"] = "root_request_protocol_diagnostic_only"
            else:
                row["validation_scope"] = "selected_complete_session_or_graph"
            row["selected_input"] = fingerprint(item["data_file"])
            source = item["directory"] / "SOURCE.json"
            if source.exists():
                row["source_manifest"] = json.loads(source.read_text())
            row["preparation"] = await offline_check(item, directory)
            value = config(item, directory, args.base_url, args.model, args.max_tokens)
            registry.bind_pipeline(value["pipeline"])
            path = directory / "run.yaml"
            path.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding="utf-8")
            row["config"] = str(path)
        except Exception as exc:
            row["preparation"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            (directory / "preparation-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        manifest["rows"].append(row)
        save(args.output / "manifest.json", manifest)
        print(plugin, row["preparation"]["status"], flush=True)
    manifest["counts"] = dict(Counter(row["preparation"]["status"] for row in manifest["rows"]))
    save(args.output / "manifest.json", manifest)
    print(json.dumps(manifest["counts"]), flush=True)


def read_facts(database: Path, run_id: str) -> dict:
    reader = SQLiteResultReader(database)
    turns = list(reader.iter_turn_records(run_id))
    attempts = list(reader.iter_attempt_records(run_id))
    trials = reader.trials(run_id)
    metrics = {trial["trial_id"]: reader.metric_points(run_id, scope="trial", scope_id=trial["trial_id"], window="overall")
               for trial in trials}
    return {"summary": reader.summary(run_id), "trials": trials,
            "turn_statuses": dict(Counter(turn["status"] for turn in turns)),
            "turn_count": len(turns), "errors": [turn.get("error") for turn in turns if turn["status"] != "succeeded"],
            "turn_records": turns, "attempt_records": attempts, "trial_overall_metrics": metrics,
            "task_quality": "not_evaluated", "tool_calling_semantics": "not_evaluated"}


def summarize(args) -> None:
    """Read existing formal facts only. This operation sends no HTTP requests."""
    prepared = args.prepared
    source = prepared / "real-inference-results.json"
    destination = prepared / "formal-evidence.json"
    if destination.exists():
        raise FileExistsError("formal-evidence.json already exists")
    results = json.loads(source.read_text())
    report = {"engine": results["engine"], "model": results["model"], "base_url": results["base_url"],
              "source_results": str(source), "source_results_sha256": fingerprint(source)["sha256"],
              "task_quality": "not_evaluated", "tool_calling_semantics": "not_evaluated", "rows": []}
    for row in results["rows"]:
        item = {key: value for key, value in row.items() if key != "facts"}
        item["transport_status"] = row.get("protocol_diagnostic_status", row["status"])
        item["measurement_status"] = "indeterminate"
        try:
            facts = read_facts(Path(row["database"]), row["run_id"])
            item["facts"] = facts
            metric_states = Counter()
            for record in [*facts["turn_records"], *facts["attempt_records"]]:
                for metric in record["metrics"].values():
                    metric_states[(metric["availability"], metric.get("unavailable_reason"))] += 1
            item["measurement_availability"] = [{"availability": key[0], "reason": key[1], "count": count}
                                                  for key, count in sorted(metric_states.items(), key=lambda value: str(value[0]))]
            item["measurement_status"] = "recorded_with_unavailable" if any(key[0] != "available" for key in metric_states) else "recorded"
            item["usage_coverage"] = {"turn_count": len(facts["turn_records"]),
                                      "turns_with_usage": sum(bool(turn.get("usage")) for turn in facts["turn_records"]),
                                      "attempt_count": len(facts["attempt_records"]),
                                      "attempts_with_usage": sum(bool(attempt.get("usage")) for attempt in facts["attempt_records"])}
            if not facts["turn_records"] or not item["usage_coverage"]["turns_with_usage"]:
                item["measurement_status"] = "indeterminate"
        except Exception as exc:
            item["formal_evidence_error"] = f"{type(exc).__name__}: {exc}"
        report["rows"].append(item)
    report["transport_counts"] = dict(Counter(row["transport_status"] for row in report["rows"]))
    report["measurement_counts"] = dict(Counter(row["measurement_status"] for row in report["rows"]))
    save(destination, report)
    print(json.dumps({"formal_evidence": str(destination), "transport_counts": report["transport_counts"],
                      "measurement_counts": report["measurement_counts"]}), flush=True)


async def run_matrix(args) -> None:
    manifest = json.loads((args.prepared / "manifest.json").read_text())
    destination = args.prepared / "real-inference-results.json"
    if destination.exists():
        raise FileExistsError("real-inference-results.json exists; prepare a fresh output directory")
    results = {"engine": manifest["engine"], "model": manifest["model"], "base_url": manifest["base_url"], "rows": []}
    save(destination, results)
    for row in manifest["rows"]:
        plugin = row["plugin"]
        if args.only and plugin not in args.only:
            continue
        result = {"plugin": plugin, "config": row.get("config"), "status": "not_run"}
        result["validation_scope"] = row.get("validation_scope")
        try:
            if row["preparation"]["status"] != "prepared_only":
                raise ValueError("offline preparation failed")
            configuration, base_dir = load_config(Path(row["config"]))
            with (args.prepared / plugin / "execution.log").open("w", encoding="utf-8") as log:
                with redirect_stdout(log), redirect_stderr(log):
                    run = await asyncio.wait_for(execute_config(configuration, base_dir), timeout=args.timeout)
            result.update(run_id=run.id, run_status=run.status, run_error=run.error)
            database = Path(run.artifacts.get("database", args.prepared / plugin / "result.sqlite"))
            result["database"] = str(database)
            result["facts"] = await asyncio.to_thread(read_facts, database, run.id)
            facts = result["facts"]
            result["status"] = "passed" if run.status == "succeeded" and facts["turn_count"] > 0 and set(facts["turn_statuses"]) == {"succeeded"} else "failed"
            if row.get("validation_scope") == "root_request_protocol_diagnostic_only":
                result["protocol_diagnostic_status"] = result["status"]
                result["status"] = "unsupported_context"
                result["reason"] = "No complete archived AgentX graph fits the service context. Root request diagnostic cannot substitute for complete graph acceptance."
        except Exception as exc:
            result.update(status="failed", error=f"{type(exc).__name__}: {exc}")
            (args.prepared / plugin / "inference-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        results["rows"].append(result)
        results["counts"] = dict(Counter(item["status"] for item in results["rows"]))
        save(destination, results)
        print(plugin, result["status"], flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    preparation = sub.add_parser("prepare")
    preparation.add_argument("--output", type=Path, required=True)
    preparation.add_argument("--engine", choices=("sglang", "vllm"), required=True)
    preparation.add_argument("--base-url", required=True)
    preparation.add_argument("--model", required=True)
    preparation.add_argument("--archive", type=Path, default=ROOT / "repository/datasets")
    preparation.add_argument("--tokenizer", type=Path, default=ROOT / "repository/tokenizer/qwen3-5")
    preparation.add_argument("--max-tokens", type=int, default=32)
    preparation.add_argument("--context-tokens", type=int, default=32768)
    preparation.add_argument("--only", nargs="+")
    execution = sub.add_parser("run")
    execution.add_argument("--prepared", type=Path, required=True)
    execution.add_argument("--only", nargs="+")
    execution.add_argument("--timeout", type=float, default=600)
    summary = sub.add_parser("summarize")
    summary.add_argument("--prepared", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        args.output, args.archive, args.tokenizer = args.output.resolve(), args.archive.resolve(), args.tokenizer.resolve()
        asyncio.run(prepare(args))
    elif args.command == "run":
        args.prepared = args.prepared.resolve()
        asyncio.run(run_matrix(args))
    else:
        args.prepared = args.prepared.resolve()
        summarize(args)


if __name__ == "__main__":
    main()
