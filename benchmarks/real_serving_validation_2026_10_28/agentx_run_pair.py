"""Run the frozen AgentX comparison only during an assigned service window."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import traceback

import yaml

from agentx_pair import OFFICIAL, ROOT, REVISION, canonical, digest, official_environment, save, write_yaml
from normalization_matrix import read_facts
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


def execute(command, log, env, timeout):
    process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                               start_new_session=True)
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
        raise


def ours_facts(database):
    reader = SQLiteResultReader(database)
    (run_id,) = reader.run_ids()
    facts = read_facts(database, run_id)
    facts["metric_windows"] = {}
    for trial in facts["trials"]:
        trial_id = trial["trial_id"]
        windows = reader.metric_windows(run_id, scope="trial", scope_id=trial_id)
        facts["metric_windows"][trial_id] = [{
            "window": window,
            "metrics": reader.metric_points(run_id, scope="trial", scope_id=trial_id, window=window["window"]),
        } for window in windows]
    return {"run_id": run_id, "facts": facts}


def audit_official_payloads(prepared, directory, *, require_all):
    oracle = json.loads((prepared / "official-runtime-oracle-model-matched.json").read_text())
    expected = {row["identity"]: row for row in oracle["requests"]}
    rows = []
    for path in sorted((directory / "native").rglob("*_raw.jsonl")):
        for line_no, line in enumerate(path.open(), 1):
            raw = json.loads(line)
            metadata = raw["metadata"]
            source_path = [metadata["source_outer_idx"]]
            if metadata.get("source_inner_idx") is not None:
                source_path.append(metadata["source_inner_idx"])
            identity = canonical([metadata["source_trace_id"], source_path])
            actual = hashlib.sha256(canonical(raw["payload"]).encode()).hexdigest()
            reference = expected.get(identity)
            rows.append({"file": str(path.relative_to(directory)), "line": line_no,
                         "identity": identity, "phase": metadata.get("phase_kind"),
                         "actual_canonical_sha256": actual,
                         "expected_canonical_sha256": reference["canonical_payload_sha256"] if reference else None,
                         "equal": reference is not None and actual == reference["canonical_payload_sha256"]})
    seen = {row["identity"] for row in rows}
    result = {"scope": "actual official raw HTTP payloads vs frozen original runtime oracle",
              "requests": rows, "observed": len(rows), "unique_sources": len(seen),
              "missing_sources": sorted(set(expected) - seen),
              "passed": bool(rows) and all(row["equal"] for row in rows)
                        and (not require_all or seen == set(expected))}
    save(directory / "actual-payload-audit.json", result)
    return result


def run(args):
    prepared, output = args.prepared.resolve(), args.output.resolve()
    manifest = json.loads((prepared / "manifest.json").read_text())
    checks = json.loads((prepared / "runtime-and-formula-verification.json").read_text())
    if not manifest["payload_verification"]["passed"] or not checks["passed"] or not checks["canonical_bodies_equal"]:
        raise ValueError("same-payload and metric oracles must pass before real execution")
    harness = OFFICIAL / "reference-harness-1.0.7"
    if (subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=harness, text=True).strip() != REVISION
            or subprocess.check_output(["git", "status", "--porcelain"], cwd=harness, text=True)):
        raise ValueError("official checkout changed since preparation")
    output.mkdir(parents=True, exist_ok=False)
    report = {"engine": args.engine, "scope": manifest["scope"], "prepared": str(prepared),
              "prepared_manifest_sha256": digest(prepared / "manifest.json"),
              "runtime_oracle_sha256": digest(prepared / "runtime-and-formula-verification.json"),
              "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "working_tree_diff": subprocess.check_output(["git", "diff"], cwd=ROOT, text=True),
              "cache": manifest["cache"], "round_order": manifest["round_order"], "runs": []}
    save(output / "runs.json", report)
    modes = ["finite"] if args.mode == "official-probe" else [args.mode] if args.mode != "all" else ["finite", "replay"]
    for mode in modes:
        for round_no, order in enumerate(manifest["round_order"], 1):
            for tool in order:
                if args.mode == "official-probe" and (round_no != 1 or tool != "official"):
                    continue
                directory = output / f"{mode}-round-{round_no}" / tool
                directory.mkdir(parents=True)
                source = prepared / f"{mode}-round-{round_no}" / f"{tool}.yaml"
                configuration = yaml.safe_load(source.read_text())
                if tool == "official":
                    configuration["benchmark"]["artifacts"]["dir"] = str(directory / "native")
                    command = [str(OFFICIAL / "reference-venv/bin/aiperf"), "profile", "--config", str(directory / "run.yaml")]
                    env = official_environment(harness)
                else:
                    configuration["pipeline"]["saver"]["settings"]["path"] = str(directory / "result.sqlite")
                    command = [str(Path(sys.executable).with_name("perf-benchmark")), "run", str(directory / "run.yaml")]
                    env = None
                write_yaml(directory / "run.yaml", configuration)
                row = {"mode": mode, "round": round_no, "tool": tool, "command": command,
                       "source_configuration_sha256": digest(source), "effective_configuration_sha256": digest(directory / "run.yaml"),
                       "configuration_changes": "artifact destination only", "started_unix_ns": time.time_ns(),
                       "status": "running"}
                report["runs"].append(row)
                save(output / "runs.json", report)
                try:
                    with (directory / "execution.log").open("w", encoding="utf-8") as log:
                        code = execute(command, log, env,
                                       timeout=300 if mode == "finite" else manifest["profile_duration_s"] + 300)
                    row["exit_code"] = code
                    row["status"] = "completed" if code == 0 else "failed"
                    if tool == "ours" and (directory / "result.sqlite").exists():
                        formal = ours_facts(directory / "result.sqlite")
                        save(directory / "formal-facts.json", formal)
                        row["run_id"] = formal["run_id"]
                        row["turn_statuses"] = formal["facts"]["turn_statuses"]
                    elif tool == "official":
                        row["native_files"] = [{"path": str(path.relative_to(directory)), "bytes": path.stat().st_size,
                                                 "sha256": digest(path)}
                                                for path in sorted((directory / "native").rglob("*")) if path.is_file()]
                        if not any(path["path"].endswith(".jsonl") for path in row["native_files"]):
                            row["status"] = "failed"
                            row["missing_evidence"] = "official native per-request JSONL was not produced"
                        audit = audit_official_payloads(prepared, directory, require_all=mode == "finite")
                        row["actual_payloads_equal"] = audit["passed"]
                        if not audit["passed"]:
                            raise ValueError("actual official payloads differ from frozen same-body oracle; comparison stopped")
                except Exception as exc:
                    row.update(status="failed", error=f"{type(exc).__name__}: {exc}")
                    (directory / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
                row["finished_unix_ns"] = time.time_ns()
                save(output / "runs.json", report)
                print(mode, round_no, tool, row["status"], flush=True)
                if row["status"] != "completed":
                    raise RuntimeError("frozen comparison stopped after first failed group; preserve evidence")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--engine", choices=["sglang", "vllm"], required=True)
    parser.add_argument("--mode", choices=["finite", "replay", "all", "official-probe"], default="all")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
