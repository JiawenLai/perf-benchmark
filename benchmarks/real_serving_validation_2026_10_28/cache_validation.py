"""Prepare or run six real cache-scope checks through the production pipeline.

Preparation never sends HTTP. Each measured case is one Run with two Trials of
four requests. Server counters are diagnostic evidence; ResultReader usage and
formal token_cache metrics remain the source for cache-effect interpretation.
Missing cached_tokens stay unobserved. reverify_cache_effect assesses isolation
only when transport already passed and every cached token is an observed integer.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
from time import time_ns

import aiohttp
from prometheus_client.parser import text_string_to_metric_families
import yaml


MODES = ("none", "salt", "first_turn_prefix")
SCOPES = ("cross_cycle", "same_cycle")
ACTIVITY_GAUGES = {
    "sglang": {"sglang:num_running_reqs", "sglang:num_queue_reqs"},
    "vllm": {"vllm:num_requests_running", "vllm:num_requests_waiting"},
}
SYSTEM = "You are a concise assistant."
ROOT = Path(__file__).resolve().parents[2]


def encode(value):
    if is_dataclass(value):
        return {field.name: getattr(value, field.name) for field in fields(value)}
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(type(value).__name__)


def save(path, value):
    path.write_text(json.dumps(value, default=encode, ensure_ascii=False, indent=2) + "\n")


def sha(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def source_identity(protocol):
    files = [Path(__file__), ROOT / "perf_benchmark/runtime/http/request.py",
             ROOT / ("perf_benchmark/plugins/executor/openai_chat/request.py" if protocol == "chat"
                     else "perf_benchmark/plugins/executor/openai_responses/__init__.py"),
             ROOT / f"perf_benchmark/plugins/executor/openai_{protocol}/rust/src/request.rs"]
    return {"git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "files_sha256": {str(path.relative_to(ROOT)): sha(path.read_bytes()) for path in files}}


async def offline_scope_evidence(messages, output, protocol):
    from perf_benchmark.core.models import Session, Turn
    from perf_benchmark.core.profiles import RequestProfile
    from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
    from perf_benchmark.pipeline.preparation.payloads import BlobStore
    from perf_benchmark.plugins.executor import openai_chat, openai_responses

    input_key = "messages" if protocol == "chat" else "input"
    payload = json.dumps({input_key: messages}, ensure_ascii=False, separators=(",", ":")).encode()
    store = BlobStore()
    ref = store.append(payload)
    store.seal()
    evidence = {"scope": "real executor build_request, no HTTP transport", "protocol": protocol,
                "source_body_sha256": sha(payload), "rows": []}
    try:
        for mode in MODES:
            options = {"base_url": "http://127.0.0.1:1", "model": "offline-only",
                       "cache_isolation": mode, "stream": True}
            if protocol == "chat":
                plugin = openai_chat.OpenAIChatExecutor(openai_chat.validate({**options, "max_tokens": 16}))
            else:
                plugin = openai_responses.ResponsesExecutor(openai_responses.validate(options))
            for scope in SCOPES:
                by_trial = []
                for trial_no in range(2):
                    trial_id = f"offline-trial-{trial_no}"
                    identities = []
                    for index in range(4):
                        cycle = index if scope == "cross_cycle" else 0
                        turn = Turn(ref, id=f"t-{trial_no}-{index}", input_kind="chat" if protocol == "chat" else "responses",
                                    requested_output_tokens=16, profile=RequestProfile(input_items=1))
                        session = Session(id=f"s-{trial_no}-{index}", turns=[turn], metadata={"cycle": cycle})
                        session.link()
                        value = AttemptInput.capture(session, turn, {}, attempt=1, payloads=store)
                        settings = plugin.settings_for_trial(ExecutorTrial(
                            trial_id, {"max_output_tokens": 16} if protocol == "responses" else {},
                        ))
                        spec = plugin.build_request(value, settings)
                        body = await spec.build_body(spec)
                        try:
                            wire = b"".join(body.segments)
                            request = json.loads(wire)
                            sent = request[input_key]
                            if protocol == "responses":
                                assert request["store"] is False
                                assert request["max_output_tokens"] == 16
                            marker = plugin.cache_marker(value, settings)
                            salt = request.get("cache_salt")
                            identity_hash = sha(salt or marker) if salt or marker else None
                            identities.append(identity_hash)
                            assert sent[0] == messages[0], "cache isolation changed system message"
                            assert sent[1]["content"] == (marker or "") + messages[1]["content"]
                            with store.view(ref) as source:
                                assert sha(bytes(source)) == sha(payload), "source payload was mutated"
                            evidence["rows"].append({
                                "mode": mode, "scope": scope, "trial": trial_no, "index": index, "cycle": cycle,
                                "wire_body_sha256": sha(wire), "wire_user_sha256": sha(sent[1]["content"]),
                                "wire_system_sha256": sha(sent[0]["content"]), "identity_sha256": identity_hash,
                                "cache_salt_present": salt is not None, "marker_present": marker is not None,
                                "store": request.get("store"),
                                "user_changed": sent[1]["content"] != messages[1]["content"],
                                "system_unchanged": True, "source_unchanged": True,
                                "request_facts": spec.request_facts,
                            })
                        finally:
                            body.release()
                    if mode == "none":
                        assert identities == [None] * 4
                    else:
                        assert len(set(identities)) == (4 if scope == "cross_cycle" else 1)
                    by_trial.append(identities)
                if mode != "none":
                    assert set(by_trial[0]).isdisjoint(by_trial[1]), "Trial identity did not change"
        evidence["status"] = "passed"
    finally:
        store.close()
    save(output / "offline-scope-evidence.json", evidence)
    return evidence["status"]


def configuration(base, output, scope, mode, dataset, protocol):
    config = json.loads(json.dumps(base))
    config["name"] = f"real-cache-{protocol}-{scope}-{mode}"
    config["observation"] = {"enabled": False, "trace_mode": "benchmark"}
    config["pipeline"]["loader"] = {"plugin": "hf-datasets", "settings": {
        "dataset": "json", "data_files": str(dataset), "split": "train", "batch_rows": 8,
    }}
    if protocol == "chat":
        config["pipeline"]["normalization"]["settings"]["multi_turn"] = False
    else:
        config["pipeline"]["normalization"] = {"plugin": "openai-responses", "settings": {
            "tokenizer_path": base["pipeline"]["normalization"]["settings"]["tokenizer_path"]}}
    config["pipeline"]["selector"] = {"plugin": "all", "settings": {}}
    executor = config["pipeline"]["executor"]["settings"]
    if protocol == "chat":
        executor.update(cache_isolation=mode, max_tokens=16, stream=True, connection_scope="trial")
    else:
        settings = {key: executor[key] for key in (
            "base_url", "model", "timeout_seconds", "verify_ssl", "extra_headers", "api_keys", "api_key_sampling"
        ) if key in executor}
        settings.update(cache_isolation=mode, stream=True, connection_scope="trial")
        bindings = config.setdefault("hooks", {}).setdefault("events", {}).setdefault("trial.before_start", [])
        bindings.append({"hook": "request-parameters", "settings": {"parameters": {"max_output_tokens": 16}}})
        config["pipeline"]["executor"] = {"plugin": "openai-responses", "settings": settings}
    config["pipeline"]["scheduler"] = {"plugin": "turn-closed-loop", "settings": {
        "max_concurrency": 1, "repetitions": 2, "stop": {"session_count": 4},
        "on_exhausted": "cycle" if scope == "cross_cycle" else "error",
    }}
    config["pipeline"]["saver"] = {"plugin": "sqlite", "settings": {"path": str(output / "results.sqlite")}}
    config["pipeline"]["exporter"] = {}
    return config


async def prepare(args):
    from perf_benchmark.app.config import load_config
    from perf_benchmark.plugins import create_registry

    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    base, base_dir = load_config(args.config)
    if (base["pipeline"]["normalization"]["plugin"] != "openai-messages" or
            base["pipeline"]["executor"]["plugin"] != "openai-chat"):
        raise ValueError("use the validated comparison openai-messages/openai-chat config")
    dataset = Path(base["pipeline"]["loader"]["settings"]["data_files"])
    if not dataset.is_absolute():
        dataset = base_dir / dataset
    first = json.loads(dataset.open().readline())
    source_user = next(message["content"] for message in first["messages"] if message["role"] == "user")
    if not isinstance(source_user, str) or not source_user:
        raise ValueError("source first user prompt must be nonempty text")
    user = "\n\n".join([source_user] * 4)
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    manifest = {"status": "prepared_only", "load_sent": False, "identity": source_identity(args.protocol),
                "protocol": args.protocol, "store": False if args.protocol == "responses" else None,
                "engine": args.engine, "engine_version": args.engine_version, "deployment_id": args.deployment_id,
                "source_config": str(args.config.resolve()), "base_dir": str(base_dir),
                "source_dataset": str(dataset), "source_dataset_sha256": sha(dataset.read_bytes()),
                "first_user_sha256": sha(source_user), "user_repeat_count": 4, "user_sha256": sha(user),
                "user_chars": len(user), "system_sha256": sha(SYSTEM),
                "requests_per_trial": 4, "trials_per_run": 2, "max_output_tokens": 16,
                "reset_method": args.reset_method, "reset_path": args.reset_path,
                "reset_success_status": args.reset_success_status, "cases": []}
    await offline_scope_evidence(messages, args.output, args.protocol)
    registry = create_registry()
    for scope in SCOPES:
        data_path = args.output / (scope + ".jsonl")
        count = 1 if scope == "cross_cycle" else 4
        records = [{"id": f"cache-{i}", "token_name": f"cache-{i}",
                    "created": "2026-10-28T00:00:00+08:00",
                    "messages" if args.protocol == "chat" else "input": messages} for i in range(count)]
        data_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records))
        for mode in MODES:
            directory = args.output / (scope + "-" + mode)
            directory.mkdir()
            config = configuration(base, directory, scope, mode, data_path, args.protocol)
            registry.bind_pipeline(config["pipeline"])
            path = directory / "Run.yaml"
            path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
            manifest["cases"].append({"scope": scope, "mode": mode, "directory": str(directory),
                                      "config": str(path), "config_sha256": sha(path.read_bytes()),
                                      "dataset": str(data_path), "dataset_sha256": sha(data_path.read_bytes())})
    save(args.output / "manifest.json", manifest)
    print(args.output / "manifest.json")


async def response(client, method, url, output):
    started = time_ns()
    async with client.request(method, url) as result:
        raw = await result.read()
        output.write_bytes(raw)
        return {"url": url, "method": method, "status": result.status,
                "started_unixtime_ns": started, "finished_unixtime_ns": time_ns(),
                "sha256": sha(raw), "bytes": len(raw)}, raw


async def metrics(client, base_url, directory, phase):
    record, raw = await response(client, "GET", base_url.rstrip("/") + "/metrics", directory / (phase + ".metrics.txt"))
    if record["status"] != 200:
        raise RuntimeError("metrics HTTP status was not 200")
    families = list(text_string_to_metric_families(raw.decode()))
    record["activity_gauges"] = [{"name": sample.name, "labels": sample.labels, "value": sample.value}
                                 for family in families if family.type == "gauge" for sample in family.samples
                                 if sample.name in set.union(*ACTIVITY_GAUGES.values())]
    record["cache_counters"] = [{"name": sample.name, "labels": sample.labels, "value": sample.value}
                                for family in families
                                if family.type == "counter"
                                for sample in family.samples
                                if not sample.name.endswith("_created") and any(
                                    word in sample.name for word in ("cache", "prefill_effective", "prompt_tokens"))]
    save(directory / (phase + "-metrics.json"), record)
    return record


def require_idle(record, engine):
    expected = ACTIVITY_GAUGES[engine]
    samples = [row for row in record["activity_gauges"] if row["name"] in expected]
    if {row["name"] for row in samples} != expected or any(row["value"] != 0 for row in samples):
        raise RuntimeError("required service running/queue gauges are missing or nonzero; no cache case sent")


def read_facts(database, run_id):
    from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

    reader = SQLiteResultReader(database)
    turns = list(reader.iter_turn_records(run_id))
    attempts = list(reader.iter_attempt_records(run_id))
    trials = reader.trials(run_id)
    points = {trial["trial_id"]: {name: value for name, value in reader.metric_points(
        run_id, scope="trial", scope_id=trial["trial_id"], window="overall",
    ).items() if name.startswith("token_cache_") or name in {"total_cached_tokens", "total_prompt_tokens"}}
              for trial in trials}
    return {"run": reader.run_record(run_id), "summary": reader.summary(run_id), "trials": trials,
            "turns": turns, "attempts": attempts, "formal_cache_metrics": points,
            "storage": reader.location}


def observed_cached_token(value):
    """Keep an explicit non-negative int. Missing and non-integers stay unobserved."""
    if type(value) is int and value >= 0:
        return value
    return None


def cache_values(facts):
    trials = facts["trials"]
    output = []
    for trial in trials:
        turns = sorted((turn for turn in facts["turns"] if turn["trial_id"] == trial["trial_id"]), key=lambda turn: turn["ordinal"])
        attempts = [[row for row in facts["attempts"] if row["turn_id"] == turn["turn_id"]] for turn in turns]
        values = [observed_cached_token(rows[0]["usage"].get("cached_tokens")) if len(rows) == 1 else None for rows in attempts]
        turn_values = [observed_cached_token(turn["usage"].get("cached_tokens")) for turn in turns]
        valid = (len(values) == 4 and values == turn_values and
                 all(type(value) is int and value >= 0 for value in values))
        output.append({"trial_id": trial["trial_id"], "cached_tokens": values,
                       "turn_cached_tokens": turn_values, "fully_observed": valid})
    return output


def _usage_complete(rows):
    if len(rows) != 2:
        return False
    for row in rows:
        values = row.get("cached_tokens")
        if not row.get("fully_observed") or not isinstance(values, list) or len(values) != 4:
            return False
        if any(type(value) is not int or value < 0 for value in values):
            return False
    return True


def interpret(cases):
    assessments = []
    by_key = {(case["scope"], case["mode"]): case for case in cases}
    for case in cases:
        result = {"scope": case["scope"], "mode": case["mode"], "cache_effect_status": "indeterminate"}
        baseline = by_key.get((case["scope"], "none"), {})
        actual = case.get("cache_usage", [])
        control = baseline.get("cache_usage", [])
        if case.get("transport_status") != "passed" or baseline.get("transport_status") != "passed":
            result["reason"] = "actual or none baseline transport failed"
        elif not _usage_complete(actual) or not _usage_complete(control):
            result["reason"] = "cached_tokens usage unavailable or incomplete; service counters cannot substitute"
        elif not any(value > 0 for row in control for value in row["cached_tokens"]):
            result["reason"] = "none baseline has no observed positive cache hit"
        elif case["mode"] == "none":
            result.update(cache_effect_status="baseline_positive", reason="real per-request cached_tokens contains positive hits")
        elif case["scope"] == "cross_cycle":
            if case["mode"] == "salt":
                isolated = all(value == 0 for row in actual for value in row["cached_tokens"])
                result.update(cache_effect_status="isolation_observed" if isolated else "cache_reuse_observed",
                              reason="salt has a new scope on every request; expected no cross-scope cached tokens")
            else:
                reduced = all(sum(row["cached_tokens"]) < sum(base["cached_tokens"]) for row, base in zip(actual, control))
                result.update(cache_effect_status="reduction_observed" if reduced else "no_reduction_observed",
                              reason="first user prefix changes each cycle; unchanged system/template prefix may still be cached")
        else:
            reused = all(any(value > row["cached_tokens"][0] for value in row["cached_tokens"][1:]) for row in actual)
            boundary = actual[1]["cached_tokens"][0] < control[1]["cached_tokens"][0]
            result.update(cache_effect_status="shared_scope_reuse_and_trial_boundary_observed" if reused and boundary else
                          "shared_scope_reuse_observed" if reused else "reuse_not_observed",
                          reason="same-cycle later requests must exceed their first request's cached tokens; second Trial receives a new identity",
                          cross_trial_first_request_reduced=boundary)
        assessments.append(result)
    return assessments


def reverify_cache_effect(cases):
    """Soft-OK re-check after transport can succeed.

    Missing cached tokens stay None. Isolation is assessed only when that case
    and its none baseline already passed transport and every cached token is an
    observed integer matching Turn usage, with the original completeness check
    satisfied. A historical transport failure stays indeterminate.
    """
    prepared = []
    for case in cases:
        usage = []
        for row in case.get("cache_usage") or []:
            tokens = [observed_cached_token(value) for value in row.get("cached_tokens") or ()]
            turn_tokens = [observed_cached_token(value) for value in row.get("turn_cached_tokens") or ()]
            usage.append({
                "trial_id": row.get("trial_id"),
                "cached_tokens": tokens,
                "turn_cached_tokens": turn_tokens,
                "fully_observed": (row.get("fully_observed") is True and len(tokens) == 4
                                   and tokens == turn_tokens and all(type(value) is int for value in tokens)),
            })
        prepared.append({**case, "cache_usage": usage})
    assessments = interpret(prepared)
    for item, case in zip(assessments, prepared, strict=True):
        item["reverify"] = "soft_ok" if item["cache_effect_status"] != "indeterminate" else "indeterminate"
        item["cached_tokens"] = [list(row["cached_tokens"]) for row in case["cache_usage"]]
    return assessments


async def run(args):
    from perf_benchmark.app.config import load_config
    from perf_benchmark.app.main import execute_config

    manifest = json.loads((args.prepared / "manifest.json").read_text())
    destination = args.prepared / "real-cache-results.json"
    if destination.exists():
        raise FileExistsError("use a freshly prepared directory; results are never overwritten")
    if manifest["identity"] != source_identity(manifest["protocol"]):
        raise ValueError("source changed since preparation; prepare a fresh frozen matrix")
    report = {"status": "running", "engine": manifest["engine"], "engine_version": manifest["engine_version"],
              "deployment_id": manifest["deployment_id"], "protocol": manifest["protocol"],
              "identity": source_identity(manifest["protocol"]), "cases": []}
    save(destination, report)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30), trust_env=False) as client:
        for case in manifest["cases"]:
            directory = Path(case["directory"])
            result = {"scope": case["scope"], "mode": case["mode"], "transport_status": "not_run", "directory": str(directory)}
            report["cases"].append(result)
            config_path = Path(case["config"])
            if sha(config_path.read_bytes()) != case["config_sha256"] or sha(Path(case["dataset"]).read_bytes()) != case["dataset_sha256"]:
                raise ValueError("prepared configuration or dataset changed")
            config, _ = load_config(config_path)
            base_url = config["pipeline"]["executor"]["settings"]["base_url"].rstrip("/")
            try:
                checked, models = await response(client, "GET", base_url + "/v1/models", directory / "models.json")
                result["service_preflight"] = checked
                expected_model = config["pipeline"]["executor"]["settings"]["model"]
                if checked["status"] != 200 or expected_model not in [row["id"] for row in json.loads(models)["data"]]:
                    raise ValueError("configured model absent from actual service /v1/models")
                result["metrics_pre_reset"] = await metrics(client, base_url, directory, "pre-reset")
                require_idle(result["metrics_pre_reset"], manifest["engine"])
                reset, body = await response(client, manifest["reset_method"], base_url + manifest["reset_path"], directory / "reset-response.txt")
            except Exception as exc:
                result.update(transport_status="aborted_reset_failed", error_type=type(exc).__name__, error=str(exc))
                report["status"] = "aborted_reset_failed"
                save(destination, report)
                raise
            result["reset"] = reset
            try:
                value = json.loads(body) if body else None
            except json.JSONDecodeError:
                value = None
            if (reset["status"] != manifest["reset_success_status"] or value is False or
                    isinstance(value, dict) and (value.get("success") is False or value.get("error") is not None)):
                result["transport_status"] = "aborted_reset_failed"
                report["status"] = "aborted_reset_failed"
                save(destination, report)
                raise RuntimeError("explicit cache reset did not succeed; no measured requests were sent for this case")
            try:
                result["metrics_before"] = await metrics(client, base_url, directory, "before")
                require_idle(result["metrics_before"], manifest["engine"])
            except Exception as exc:
                result.update(transport_status="aborted_metrics_failed", error_type=type(exc).__name__, error=str(exc))
                report["status"] = "aborted_metrics_failed"
                save(destination, report)
                raise
            try:
                measured = await asyncio.wait_for(execute_config(config, Path(manifest["base_dir"])), timeout=args.timeout)
                result.update(run_id=measured.id, run_status=measured.status, run_error=measured.error)
                facts = await asyncio.to_thread(read_facts, directory / "results.sqlite", measured.id)
                save(directory / "formal-resultreader.json", facts)
                result["cache_usage"] = cache_values(facts)
                result["formal_cache_metrics"] = facts["formal_cache_metrics"]
                valid = (measured.status == "succeeded" and len(facts["trials"]) == 2 and
                         len(facts["turns"]) == 8 and len(facts["attempts"]) == 8 and
                         all(row["status"] == "succeeded" for row in [*facts["turns"], *facts["attempts"]]))
                result["transport_status"] = "passed" if valid else "failed"
            except Exception as exc:
                result.update(transport_status="failed", error_type=type(exc).__name__, error=str(exc))
            save(destination, report)
            try:
                result["metrics_after"] = await metrics(client, base_url, directory, "after")
                result["counter_observation_status"] = "complete"
            except Exception as exc:
                result.update(counter_observation_status="unavailable", counter_error_type=type(exc).__name__,
                              counter_error=str(exc))
            report["cache_assessments"] = reverify_cache_effect(report["cases"])
            save(destination, report)
            print(case["scope"], case["mode"], result["transport_status"], flush=True)
    report["final_identity"] = source_identity(manifest["protocol"])
    report["status"] = "completed" if all(case["transport_status"] == "passed" for case in report["cases"]) else "completed_with_failures"
    if report["identity"] != report["final_identity"]:
        report["status"] = "indeterminate_source_changed"
    report["note"] = (
        "Process completion is separate from cache_effect_status; no TTFT-based cache inference "
        "or missing-value substitution. Soft-OK re-verify assesses isolation only when transport "
        "already passed and every cached token is an observed integer."
    )
    report["cache_assessment_status"] = "indeterminate" if any(
        item["cache_effect_status"] == "indeterminate" for item in report["cache_assessments"]
    ) else "observed"
    save(destination, report)
    return 0 if report["status"] == "completed" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preparation = commands.add_parser("prepare")
    preparation.add_argument("--config", type=Path, required=True)
    preparation.add_argument("--engine", choices=("sglang", "vllm"), required=True)
    preparation.add_argument("--engine-version", required=True)
    preparation.add_argument("--protocol", choices=("chat", "responses"), required=True)
    preparation.add_argument("--deployment-id", required=True)
    preparation.add_argument("--reset-method", choices=("GET", "POST"), required=True)
    preparation.add_argument("--reset-path", required=True)
    preparation.add_argument("--reset-success-status", type=int, required=True)
    preparation.add_argument("--output", type=Path, required=True)
    execution = commands.add_parser("run")
    execution.add_argument("--prepared", type=Path, required=True)
    execution.add_argument("--timeout", type=float, default=240)
    args = parser.parse_args()
    if args.command == "prepare":
        if not args.reset_path.startswith("/") or "?" in args.reset_path:
            parser.error("reset-path must be an explicitly verified absolute service path")
        asyncio.run(prepare(args))
    else:
        raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
