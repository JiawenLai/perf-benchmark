"""Frozen, single-attempt resource evidence around the public benchmark CLI.

Diagnostic files are not an alternate Run result store. Formal values are read
after the process and its descendants exit, through the existing ResultReader.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

import psutil
import yaml


SCHEMA = "long-run-resources-v1"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
_ENV = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _number(value, name, *, zero=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (not zero and value == 0):
        raise ValueError(f"invalid {name}")
    return value


def _path(base, value):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("invalid path")
    return (base / Path(value).expanduser()).absolute()


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _file(path):
    return {"path": str(path), "sha256": _hash(path), "bytes": path.stat().st_size}


def _source(checkout):
    """Include dirty Python/Rust and the actually loaded native library, not tests."""
    files = [p for p in (checkout / "pyproject.toml", checkout / "uv.lock") if p.is_file()]
    for directory, children, names in os.walk(checkout / "perf_benchmark"):
        children[:] = sorted(name for name in children if name not in {"target", "__pycache__", "workbench"})
        files.extend(Path(directory) / name for name in names
                     if Path(name).suffix in {".py", ".rs", ".toml", ".lock", ".so", ".pyd"})
    if not files:
        raise ValueError("source_not_found")
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(str(path.relative_to(checkout)).encode() + b"\0" + _hash(path).encode() + b"\n")
    git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout,
                         capture_output=True, text=True, timeout=10, check=False)
    return {"sha256": digest.hexdigest(), "files": len(files),
            "git_commit": git.stdout.strip() if git.returncode == 0 else None}


def _config_conditions(path):
    value = yaml.safe_load(path.read_text())
    if not isinstance(value, dict):
        raise ValueError("config must be an object")
    # The harness never copies config bodies and never puts credentials in argv.
    # Reject direct credential fields; existing api_keys.env / judge.api_key_env
    # remain the project's supported source for credentials.
    def credentials(node):
        if isinstance(node, dict):
            for key, item in node.items():
                if str(key).lower() in {"api_key", "password", "authorization", "proxy-authorization"} and item:
                    raise ValueError("use environment credential references")
                credentials(item)
        elif isinstance(node, list):
            for item in node:
                credentials(item)
    credentials(value)
    scheduler = value["pipeline"]["scheduler"]
    settings = scheduler.get("settings", {})
    if scheduler["plugin"] == "turn-closed-loop":
        mode, target = "concurrency", settings["max_concurrency"]
    elif scheduler["plugin"] == "turn-open-loop":
        mode, target = "rps", settings["request_rate"]
    else:
        raise ValueError("resource acceptance requires a fixed concurrency or fixed RPS scheduler")
    quality = value.get("response_quality", {})
    enabled = quality.get("enabled", False)
    checkers = (["rules"] if enabled and quality.get("rules", {}).get("enabled", True) else [])
    if enabled and quality.get("judge", {}).get("enabled", True):
        checkers.append("judge")
    return {"load": {"mode": mode, "target": target,
                     "duration_s": settings.get("stop", {}).get("duration_s")},
            "quality": "+".join(checkers) if checkers else "off", "seed": value.get("seed", 0)}


def freeze_manifest(path):
    base = path.resolve().parent
    plan = json.loads(path.read_text())
    fields = {"version", "purpose", "sample_interval_s", "datasets", "environment_evidence",
              "required_environment", "cells"}
    if not isinstance(plan, dict) or set(plan) != fields or plan["version"] != 1:
        raise ValueError("manifest fields/version do not match the documented template")
    if plan["purpose"] not in {"functional", "performance", "24h"}:
        raise ValueError("invalid purpose")
    _number(plan["sample_interval_s"], "sample interval")
    if not isinstance(plan["required_environment"], list) or any(
            not isinstance(name, str) or not _ENV.fullmatch(name) for name in plan["required_environment"]):
        raise ValueError("required_environment must contain environment variable names only")
    if not isinstance(plan["datasets"], list) or not plan["datasets"]:
        raise ValueError("at least one fixed dataset is required")
    plan["datasets"] = [_file(_path(base, value)) for value in plan["datasets"]]
    if not isinstance(plan["environment_evidence"], list) or (
            plan["purpose"] != "functional" and not plan["environment_evidence"]):
        raise ValueError("performance/24h requires fixed environment evidence files")
    plan["environment_evidence"] = [_file(_path(base, value)) for value in plan["environment_evidence"]]
    if not isinstance(plan["cells"], list) or not plan["cells"]:
        raise ValueError("at least one predeclared cell is required")
    names = set()
    cell_fields = {"name", "checkout", "python", "config", "engine", "variant", "quality", "load",
                   "timeout_s", "shutdown_grace_s", "paths", "external_pids", "budgets"}
    for cell in plan["cells"]:
        if not isinstance(cell, dict) or set(cell) != cell_fields:
            raise ValueError("cell fields do not match the documented template")
        name = cell["name"]
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in names:
            raise ValueError("cell names must be unique safe identifiers")
        names.add(name)
        if cell["variant"] not in {"baseline", "candidate"} or not _NAME.fullmatch(cell["engine"]):
            raise ValueError("invalid engine/variant")
        for key in ("timeout_s", "shutdown_grace_s"):
            _number(cell[key], key)
        for key in ("checkout", "python", "config"):
            cell[key] = str(_path(base, cell[key]))
        if not Path(cell["python"]).is_file():
            raise ValueError("python executable not found")
        conditions = _config_conditions(Path(cell["config"]))
        if cell["load"] != conditions["load"] or cell["quality"] != conditions["quality"]:
            raise ValueError("declared load/quality differs from Run YAML")
        _number(cell["load"]["target"], "target")
        if cell["load"]["duration_s"] is not None:
            _number(cell["load"]["duration_s"], "duration")
        cell["seed"] = conditions["seed"]
        budgets = cell["budgets"]
        if set(budgets) != {"rss_bytes", "minimum_free_bytes", "path_bytes"}:
            raise ValueError("budgets require rss_bytes, minimum_free_bytes and path_bytes")
        _number(budgets["rss_bytes"], "RSS budget")
        _number(budgets["minimum_free_bytes"], "free space budget", zero=True)
        for label, maximum in budgets["path_bytes"].items():
            if label not in {"output", "temporary", *cell["paths"]}:
                raise ValueError("disk budget has no monitored path")
            _number(maximum, "path budget", zero=True)
        for label, directory in cell["paths"].items():
            if not _NAME.fullmatch(label) or label in {"output", "temporary"}:
                raise ValueError("invalid path label")
            cell["paths"][label] = str(_path(base, directory))
        cell["external_processes"] = {}
        for label, pid in cell.pop("external_pids").items():
            if not _NAME.fullmatch(label) or label == "benchmark" or type(pid) is not int or pid <= 0:
                raise ValueError("invalid external process label/pid")
            process = psutil.Process(pid)
            cell["external_processes"][label] = {"pid": pid, "created": process.create_time()}
        cell["source"] = _source(Path(cell["checkout"]))
        cell["config_sha256"] = _hash(Path(cell["config"]))
    if plan["purpose"] == "24h":
        for engine in {c["engine"] for c in plan["cells"]}:
            cells = [c for c in plan["cells"] if c["engine"] == engine]
            needed = {(v, mode) for v in ("baseline", "candidate") for mode in ("concurrency", "rps")}
            if not needed <= {(c["variant"], c["load"]["mode"]) for c in cells} or any(
                    (c["load"]["duration_s"] or 0) < 86400 for c in cells):
                raise ValueError("24h_matrix requires baseline/candidate fixed concurrency and RPS, each >=86400s")
    return {"schema": SCHEMA, "frozen_at": _now(), "rounds_per_cell": 1,
            "harness_sha256": _hash(Path(__file__)), **plan}


def _verify(plan):
    if plan.get("schema") != SCHEMA or plan.get("rounds_per_cell") != 1:
        raise ValueError("not a frozen resource manifest")
    if plan.get("harness_sha256") != _hash(Path(__file__)):
        raise ValueError("input_drift: harness")
    for item in [*plan["datasets"], *plan["environment_evidence"]]:
        if _hash(Path(item["path"])) != item["sha256"]:
            raise ValueError("input_drift: dataset")
    for cell in plan["cells"]:
        if (_source(Path(cell["checkout"])) != cell["source"]
                or _hash(Path(cell["config"])) != cell["config_sha256"]):
            raise ValueError("input_drift: source/config")
    for name in plan["required_environment"]:
        if not os.environ.get(name):
            raise ValueError(f"missing_environment: {name}")


def _disk(path):
    total = files = 0
    def walk_error(error):
        raise error
    try:
        if not path.exists():
            return {"bytes": 0, "files": 0, "status": "absent"}
        entries = [path] if path.is_file() else None
        walk = [(None, None, entries)] if entries is not None else os.walk(path, followlinks=False, onerror=walk_error)
        for directory, _, names in walk:
            for name in names:
                item = name if entries is not None else Path(directory) / name
                try:
                    if item.is_symlink():
                        continue
                    total += item.stat().st_size
                    files += 1
                except FileNotFoundError:
                    continue  # A spool/temporary file can finish between enumeration and stat.
                if files >= 100000:
                    return {"bytes": total, "files": files, "status": "scan_limit"}
        return {"bytes": total, "files": files, "status": "observed"}
    except OSError:
        return {"bytes": total, "files": files, "status": "read_error"}


class Sampler:
    """O(current processes + monitored paths) memory; samples stream straight to disk."""

    def __init__(self, pid, paths, external):
        self.root = psutil.Process(pid)
        self.paths, self.external = paths, external
        self.known = {}
        self.cpu_seconds = 0.0
        self.peaks = {"rss_bytes": 0, "process_count": 0, "fds": 0, "path_bytes": {}}
        self.minimum_free = None
        self.incomplete = False

    def sample(self):
        start = time.monotonic_ns()
        targets = {}
        try:
            targets[self.root.pid] = (self.root, "benchmark")
            targets.update({p.pid: (p, "benchmark") for p in self.root.children(recursive=True)})
        except psutil.Error:
            pass
        # A descendant may be born and orphaned between samples. After launcher
        # exit, the POSIX group remains our ownership boundary even if neither
        # children() nor the previous sample ever observed that descendant.
        try:
            root_exited = not self.root.is_running() or self.root.status() == psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            root_exited = True
        if os.name == "posix" and root_exited:
            for process in psutil.process_iter():
                try:
                    if os.getpgid(process.pid) == self.root.pid:
                        targets.setdefault(process.pid, (process, "benchmark"))
                except ProcessLookupError:
                    pass
                except PermissionError:
                    self.incomplete = True
        for label, identity in self.external.items():
            try:
                process = psutil.Process(identity["pid"])
                if process.create_time() != identity["created"]:
                    raise psutil.NoSuchProcess(process.pid)
                targets.setdefault(process.pid, (process, label))
                for child in process.children(recursive=True):
                    targets.setdefault(child.pid, (child, label))
            except psutil.Error:
                self.incomplete = True
        # Retain current descendants if the launcher exits before they do.
        for identity, previous in self.known.items():
            if previous["group"] == "benchmark":
                try:
                    process = psutil.Process(identity[0])
                    if process.create_time() == identity[1]:
                        targets.setdefault(process.pid, (process, "benchmark"))
                except psutil.Error:
                    pass
        rows, current = [], {}
        for process, group in targets.values():
            try:
                if process.status() == psutil.STATUS_ZOMBIE:
                    continue
                with process.oneshot():
                    identity = (process.pid, process.create_time())
                    cpu = sum(process.cpu_times()[:2])
                    prior = self.known.get(identity)
                    delta = max(0.0, cpu - (prior["cpu"] if prior else 0.0)) if group == "benchmark" or prior else 0.0
                    self.cpu_seconds += delta
                    row = {"pid": process.pid, "created": identity[1], "group": group,
                           "name": process.name(), "rss_bytes": process.memory_info().rss,
                           "cpu_delta_seconds": delta, "threads": process.num_threads(),
                           "fds": process.num_fds() if hasattr(process, "num_fds") else None}
                    try:
                        io = process.io_counters()
                        row["io_bytes"] = {"read": io.read_bytes, "write": io.write_bytes}
                        row["io_availability"] = "available"
                    except (AttributeError, NotImplementedError, psutil.AccessDenied):
                        row["io_bytes"] = None
                        row["io_availability"] = "platform_unavailable"
                    rows.append(row)
                    current[identity] = {"cpu": cpu, "group": group}
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                pass
            except psutil.AccessDenied:
                self.incomplete = True
        self.known = current
        sizes = {label: _disk(path) for label, path in self.paths.items()}
        for label, size in sizes.items():
            self.peaks["path_bytes"][label] = max(self.peaks["path_bytes"].get(label, 0), size["bytes"])
            self.incomplete |= size["status"] not in {"observed", "absent"}
        free = min(psutil.disk_usage(path if path.is_dir() else path.parent).free
                   for path in self.paths.values() if path.exists())
        self.minimum_free = min(free, self.minimum_free) if self.minimum_free is not None else free
        rss, fds = sum(r["rss_bytes"] for r in rows), sum(r["fds"] or 0 for r in rows)
        self.peaks["rss_bytes"] = max(self.peaks["rss_bytes"], rss)
        self.peaks["fds"] = max(self.peaks["fds"], fds)
        self.peaks["process_count"] = max(self.peaks["process_count"], len(rows))
        return {"monotonic_ns": start, "wall_time": _now(), "processes": rows,
                "rss_bytes": rss, "paths": sizes, "minimum_free_bytes": free,
                "sample_cost_ns": time.monotonic_ns() - start}


def _terminate(process, grace):
    """Attempt cleanup once and return a sanitized failure, never infer exit from EPERM."""
    phase = "signal_term"
    probe_error = None
    try:
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                return
        else:
            process.terminate()
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            phase = "poll"
            process.poll()  # Reap the launcher without assuming its children exited.
            if os.name == "posix":
                phase = "probe_group"
                try:
                    os.killpg(process.pid, 0)
                except ProcessLookupError:
                    return probe_error
                except PermissionError as error:
                    # An unobservable group may still contain live descendants.
                    # Keep the failure, but finish the normal grace/KILL sequence.
                    probe_error = {"type": type(error).__name__, "phase": phase}
            elif process.returncode is not None:
                return
            time.sleep(min(0.02, max(0, deadline - time.monotonic())))
        phase = "signal_kill"
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        elif process.poll() is None:
            process.kill()
        phase = "wait"
        process.wait(timeout=grace)
    except Exception as error:
        return probe_error or {"type": type(error).__name__, "phase": phase}
    return probe_error


_FORMAL_READER = '''
from dataclasses import asdict
import json
from pathlib import Path
import sys
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path, read_info

try:
    path = Path(sys.argv[1])
    reader = SQLiteSaver.open_reader(str(path))
    records = []
    for run_id in reader.run_ids():
        run = reader.run_record(run_id)
        trials = []
        for trial in reader.trials(run_id):
            trial_id = trial['trial_id']
            trials.append({key: trial.get(key) for key in (
                'trial_id', 'status', 'started_at', 'finished_at', 'turn_count',
                'load_profile', 'resource_limits', 'scheduling', 'validity')})
            trials[-1]['windows'] = reader.metric_windows(run_id, scope='trial', scope_id=trial_id)
            trials[-1]['metrics'] = reader.metric_points(
                run_id, scope='trial', scope_id=trial_id, window='overall')
        records.append({'run_id': run_id, 'status': run.status,
            'started_at': run.started_at, 'finished_at': run.finished_at,
            'counts': {k: v for k, v in reader.summary(run_id).items() if k.endswith('_count')},
            'quality': [asdict(item) for item in reader.quality_summary(run_id)] if sys.argv[2] == 'enabled' else [],
            'metrics': reader.metric_points(run_id, scope='run', scope_id=run_id, window='overall'),
            'windows': reader.metric_windows(run_id, scope='run', scope_id=run_id), 'trials': trials})
    info = read_info(archive_path(path), verify=True, verify_details=True)
    result = {'status': 'available', 'path': str(path), 'runs': records,
        'archive': {'path': str(archive_path(path)), 'sqlite_schema': info['sqlite_schema'],
            'archive_version': info['archive_version'], 'measurement_contract': info['measurement_contract'],
            'verified': True}}
except Exception as error:
    result = {'status': 'unavailable', 'reason': type(error).__name__}
print(json.dumps(result, allow_nan=False))
'''


def _formal(path, cell):
    """Use each revision's public reader, including its own schema validation.

    This adapter compares two executables; it does not migrate result databases
    or make the production reader accept another revision's schema.
    """
    if not path.is_file():
        return {"status": "unavailable", "reason": "result_not_created"}
    try:
        result = subprocess.run([cell["python"], "-c", _FORMAL_READER, str(path),
                                 "enabled" if cell["quality"] != "off" else "disabled"],
                                cwd=cell["checkout"], capture_output=True, text=True, timeout=300,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        if result.returncode != 0:
            return {"status": "unavailable", "reason": "reader_process_failed"}
        return {**json.loads(result.stdout), "reader_checkout": cell["checkout"]}
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        return {"status": "unavailable", "reason": type(error).__name__}


def run_cell(cell, directory, interval, plan):
    directory.mkdir()
    temporary = directory / "temporary"
    temporary.mkdir()
    result_path = directory / "result.sqlite"
    paths = {"output": directory, "temporary": temporary,
             **{label: Path(value) for label, value in cell["paths"].items()}}
    command = [cell["python"], "-m", "perf_benchmark", "run", cell["config"],
               "--output-database", str(result_path)]
    env = dict(os.environ, TMPDIR=str(temporary), TMP=str(temporary), TEMP=str(temporary),
               PYTHONDONTWRITEBYTECODE="1", NO_COLOR="1")
    record = {"name": cell["name"], "started_at": _now(), "status": "starting",
              "command": command, "performance_passed": None, "remaining_pids": None,
              "cleanup_confirmed": False}
    started = time.monotonic()
    timed_out = interrupted = False
    process = sampler = None
    last_sample = None
    phase = "open_logs"
    try:
        with (directory / "stdout.log").open("xb") as out, (directory / "stderr.log").open("xb") as err, \
                (directory / "resources.jsonl").open("x") as samples:
            phase = "launch"
            process = subprocess.Popen(command, cwd=cell["checkout"], env=env, stdout=out, stderr=err,
                                       stdin=subprocess.DEVNULL, start_new_session=True)
            record["pid"] = process.pid
            phase = "initialize_sampler"
            sampler = Sampler(process.pid, paths, cell["external_processes"])
            while True:
                # Reap/observe launcher exit before the group scan. If it exits
                # during this sample, code remains None until the next iteration.
                phase = "poll"
                code = process.poll()
                phase = "sample"
                sample = last_sample = sampler.sample()
                phase = "write_sample"
                samples.write(json.dumps(sample, allow_nan=False) + "\n")
                samples.flush()
                descendants = [r["pid"] for r in sample["processes"]
                               if r["group"] == "benchmark" and r["pid"] != process.pid]
                if code is not None and not descendants:
                    break
                if time.monotonic() - started >= cell["timeout_s"]:
                    timed_out = True
                    break
                time.sleep(min(interval, max(0, cell["timeout_s"] - (time.monotonic() - started))))
            if not timed_out:
                phase = "wait"
                process.wait(timeout=cell["shutdown_grace_s"])
    except KeyboardInterrupt:
        interrupted = True
    except Exception as error:
        record["error_type"] = type(error).__name__
        record["error_phase"] = phase
    finally:
        if process is not None and (timed_out or interrupted or record.get("error_type")):
            cleanup_error = _terminate(process, cell["shutdown_grace_s"])
            if cleanup_error:
                record["cleanup_error"] = cleanup_error
        try:
            record["exit_code"] = process.poll() if process is not None else None
        except Exception as error:
            record["exit_code"] = None
            record["final_process_error"] = {"type": type(error).__name__, "phase": "poll"}
        record["finished_at"] = _now()
        record["elapsed_s"] = time.monotonic() - started
        if sampler is not None:
            try:
                sample = last_sample = sampler.sample()
                record["remaining_pids"] = [r["pid"] for r in sample["processes"] if r["group"] == "benchmark"]
            except Exception as error:
                sampler.incomplete = True
                record["final_sample_error"] = {"type": type(error).__name__, "phase": "sample"}
            record.update(peaks=sampler.peaks, sampled_cpu_seconds=sampler.cpu_seconds,
                          minimum_free_bytes=sampler.minimum_free, sampling_incomplete=sampler.incomplete)
        else:
            record.update(peaks={}, sampling_incomplete=True)
        record["last_observed_pids"] = ([r["pid"] for r in last_sample["processes"] if r["group"] == "benchmark"]
                                        if last_sample is not None else None)
        record["cleanup_confirmed"] = (record["exit_code"] is not None and not record.get("cleanup_error")
                                       and not record["sampling_incomplete"] and record["remaining_pids"] == [])
        failures = []
        if sampler is not None:
            budget = cell["budgets"]
            if sampler.peaks["rss_bytes"] > budget["rss_bytes"]:
                failures.append("rss_bytes")
            if sampler.minimum_free is not None and sampler.minimum_free < budget["minimum_free_bytes"]:
                failures.append("minimum_free_bytes")
            failures.extend(f"path_bytes.{label}" for label, maximum in budget["path_bytes"].items()
                            if sampler.peaks["path_bytes"].get(label, 0) > maximum)
        record["budget_failures"] = failures
        record["formal_result"] = (_formal(result_path, cell) if record["cleanup_confirmed"] else
                                   {"status": "unavailable", "reason": "cleanup_unconfirmed"})
        try:
            _verify(plan)
            record["inputs_unchanged"] = True
        except (ValueError, OSError):
            record["inputs_unchanged"] = False
        record["status"] = ("interrupted" if interrupted else "timed_out" if timed_out else
                            "incomplete" if record.get("error_type") else
                            "process_failed" if record["exit_code"] not in (None, 0) else
                            "budget_exceeded" if failures else
                            "run_failed" if any(r["status"] != "succeeded"
                                                for r in record["formal_result"].get("runs", [])) else
                            "incomplete" if (record.get("error_type") or not record["cleanup_confirmed"]
                                             or not record["inputs_unchanged"]
                                             or record["formal_result"]["status"] != "available") else
                            "evidence_complete")
        _write(directory / "cell.json", record)
    return record


def run_manifest(path, output):
    if os.name != "posix":
        raise ValueError("resource launcher requires a POSIX client")
    plan = json.loads(path.read_text())
    _verify(plan)
    output.mkdir(parents=True, exist_ok=False)
    _write(output / "manifest.json", plan)
    report = {"schema": SCHEMA, "kind": "resource-diagnostic", "manifest_sha256": _hash(path),
              "purpose": plan["purpose"], "started_at": _now(), "cells": [],
              "performance_passed": None,
              "limitations": ["CPU is sampled process-time deltas; very short-lived children may be missed",
                              "RSS is a sampled high-water mark, not an enforced memory limit",
                              "path bytes are logical file sizes; overlapping paths must not be summed",
                              "sampling overhead is included and recorded; no formal metric is corrected"]}
    _write(output / "report.json", report)
    for cell in plan["cells"]:
        _verify(plan)
        result = run_cell(cell, output / cell["name"], plan["sample_interval_s"], plan)
        report["cells"].append(result)
        _write(output / "report.json", report)
        if result["status"] != "evidence_complete":
            break  # Stop on the first failure; never retry or silently proceed to another cell.
    report["finished_at"] = _now()
    report["status"] = ("evidence_complete" if len(report["cells"]) == len(plan["cells"])
                        and all(c["status"] == "evidence_complete" for c in report["cells"]) else "incomplete")
    _write(output / "report.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("freeze", "run"):
        command = commands.add_parser(action)
        command.add_argument("manifest", type=Path)
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "freeze":
            frozen = freeze_manifest(args.manifest)
            with args.output.open("x") as stream:
                stream.write(json.dumps(frozen, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
            print(json.dumps({"status": "frozen", "output": str(args.output)}))
            return 0
        report = run_manifest(args.manifest, args.output.resolve())
        print(json.dumps({"status": report["status"], "output": str(args.output)}))
        return 0 if report["status"] == "evidence_complete" else 1
    except (ValueError, TypeError, KeyError, OSError, psutil.Error, yaml.YAMLError) as error:
        # Never echo YAML/parser errors or a command/environment value.
        message = str(error) if isinstance(error, ValueError) and not isinstance(error, (json.JSONDecodeError,)) else type(error).__name__
        print(f"long-run-resources: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
