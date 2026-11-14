"""Exercise the diagnostic launcher with real disposable subprocesses, never a GPU."""
import json
import errno
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import psutil
import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]


def invoke(*arguments):
    return subprocess.run([sys.executable, "-m", "benchmarks.long_run_resources", *map(str, arguments)],
                          cwd=ROOT, capture_output=True, text=True, timeout=20)


def plan(tmp_path, *, exit_code=0, wait=0.35, rss_budget=10**9):
    checkout = tmp_path / "checkout"
    package = checkout / "perf_benchmark"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    # The launcher boundary is real: its child creates a descendant and temporary
    # disk bytes, then exits. No serving/performance success is fabricated.
    (package / "__main__.py").write_text(
        "import os, pathlib, subprocess, sys, time\n"
        "pathlib.Path(os.environ['TMPDIR'], 'spilled.bin').write_bytes(b'x' * 16384)\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(0.25)'])\n"
        "print('fixture stdout', flush=True)\n"
        "print('fixture stderr', file=sys.stderr, flush=True)\n"
        f"time.sleep({wait!r})\n"
        "child.wait()\n"
        f"raise SystemExit({exit_code})\n"
    )
    config = checkout / "run.yaml"
    config.write_text(yaml.safe_dump({"seed": 7, "pipeline": {
        "scheduler": {"plugin": "turn-closed-loop", "settings": {
            "max_concurrency": 1, "stop": {"duration_s": 0.1}, "on_exhausted": "cycle"}},
        "executor": {"plugin": "openai-chat", "settings": {"model": "fixture"}},
    }}))
    dataset = tmp_path / "dataset.jsonl"
    dataset.write_text('{"messages": []}\n')
    template = tmp_path / "template.json"
    template.write_text(json.dumps({
        "version": 1, "purpose": "functional", "sample_interval_s": 0.05,
        "datasets": [str(dataset)], "environment_evidence": [], "required_environment": [],
        "cells": [{"name": "one", "checkout": str(checkout), "python": sys.executable,
                   "config": str(config), "engine": "fixture", "variant": "candidate",
                   "quality": "off", "load": {"mode": "concurrency", "target": 1,
                                                   "duration_s": 0.1},
                   "timeout_s": 5, "shutdown_grace_s": 0.2, "paths": {},
                   "external_pids": {}, "budgets": {"rss_bytes": rss_budget,
                       "minimum_free_bytes": 0, "path_bytes": {"temporary": 1024**2}}}],
    }))
    return template, config, dataset, package


def freeze(template, destination):
    result = invoke("freeze", template, "--output", destination)
    assert result.returncode == 0, result.stderr
    return json.loads(destination.read_text())


def test_frozen_inputs_reject_drift_before_starting_any_workload(tmp_path):
    template, config, dataset, package = plan(tmp_path)
    manifest = tmp_path / "manifest.json"
    frozen = freeze(template, manifest)
    assert frozen["datasets"][0]["sha256"]
    assert frozen["cells"][0]["source"]["sha256"]
    dataset.write_text("changed after freeze\n")
    output = tmp_path / "evidence"
    result = invoke("run", manifest, "--output", output)
    assert result.returncode != 0
    assert "input_drift" in result.stderr
    assert not (output / "one" / "stdout.log").exists()


def test_process_tree_and_disk_samples_preserve_failure_without_retry(tmp_path):
    template, *_ = plan(tmp_path, exit_code=7)
    manifest = tmp_path / "manifest.json"
    freeze(template, manifest)
    output = tmp_path / "evidence"
    result = invoke("run", manifest, "--output", output)
    assert result.returncode == 1, result.stderr
    report = json.loads((output / "report.json").read_text())
    cell = report["cells"][0]
    assert cell["exit_code"] == 7 and cell["status"] == "process_failed"
    assert cell["peaks"]["process_count"] >= 2
    assert cell["peaks"]["rss_bytes"] > 0
    assert cell["peaks"]["path_bytes"]["temporary"] >= 16384
    assert cell["performance_passed"] is None
    assert "fixture stdout" in (output / "one" / "stdout.log").read_text()
    assert "fixture stderr" in (output / "one" / "stderr.log").read_text()
    samples = [json.loads(line) for line in (output / "one" / "resources.jsonl").read_text().splitlines()]
    assert len(samples) >= 2 and all("monotonic_ns" in sample for sample in samples)
    repeated = invoke("run", manifest, "--output", output)
    assert repeated.returncode != 0
    assert json.loads((output / "report.json").read_text())["cells"][0]["exit_code"] == 7


def test_budget_excess_and_missing_formal_result_never_report_acceptance(tmp_path):
    template, *_ = plan(tmp_path, rss_budget=1)
    manifest = tmp_path / "manifest.json"
    freeze(template, manifest)
    output = tmp_path / "evidence"
    result = invoke("run", manifest, "--output", output)
    assert result.returncode == 1, result.stderr
    cell = json.loads((output / "report.json").read_text())["cells"][0]
    assert cell["exit_code"] == 0
    assert "rss_bytes" in cell["budget_failures"]
    assert cell["formal_result"]["status"] == "unavailable"
    assert cell["status"] != "evidence_complete"


def test_timeout_keeps_evidence_and_reaps_launched_process_group(tmp_path):
    template, *_ = plan(tmp_path, wait=10)
    value = json.loads(template.read_text())
    value["cells"][0]["timeout_s"] = 0.2
    template.write_text(json.dumps(value))
    manifest = tmp_path / "manifest.json"
    freeze(template, manifest)
    output = tmp_path / "evidence"
    result = invoke("run", manifest, "--output", output)
    assert result.returncode == 1, result.stderr
    cell = json.loads((output / "report.json").read_text())["cells"][0]
    assert cell["status"] == "timed_out"
    assert cell["remaining_pids"] == []
    with pytest.raises(ProcessLookupError):
        os.kill(cell["pid"], 0)


@pytest.fixture
def owned_resource_launchers(monkeypatch):
    """Keep cleanup independent of the syscall fault injected by these tests."""
    original_popen, original_killpg = subprocess.Popen, os.killpg
    launched = []

    def launch(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        if kwargs.get("start_new_session"):
            launched.append((process, psutil.Process(process.pid).create_time()))
        return process

    monkeypatch.setattr(subprocess, "Popen", launch)
    yield launched, original_killpg
    for process, created in launched:
        try:
            current = psutil.Process(process.pid)
            if current.create_time() == created and current.status() != psutil.STATUS_ZOMBIE:
                original_killpg(process.pid, signal.SIGKILL)
        except psutil.NoSuchProcess:
            pass
        process.wait(timeout=2)


def timeout_manifest(tmp_path, *, timeout=0.2, wait=10):
    from benchmarks.long_run_resources import freeze_manifest

    template, *_ = plan(tmp_path, wait=wait)
    value = json.loads(template.read_text())
    value["cells"][0]["timeout_s"] = timeout
    value["cells"].append({**value["cells"][0], "name": "must-not-start"})
    template.write_text(json.dumps(value))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(freeze_manifest(template)))
    return manifest


@pytest.mark.parametrize("denied_signal, phase", [
    (signal.SIGTERM, "signal_term"), (0, "probe_group"),
])
def test_cleanup_permission_failure_preserves_cell_and_stops_without_retry(
        tmp_path, monkeypatch, owned_resource_launchers, denied_signal, phase):
    from benchmarks import long_run_resources as resources

    manifest = timeout_manifest(tmp_path)
    output = tmp_path / "evidence"
    launched, original_killpg = owned_resource_launchers
    signals = []

    def deny_owned_group(pgid, sig):
        assert pgid in {process.pid for process, _ in launched}
        signals.append(sig)
        if sig == denied_signal:
            raise PermissionError(errno.EPERM, "synthetic private exception content")
        return original_killpg(pgid, sig)

    monkeypatch.setattr(os, "killpg", deny_owned_group)
    monkeypatch.setattr(sys, "argv", ["long-run-resources", "run", str(manifest), "--output", str(output)])
    assert resources.main() == 1
    report = json.loads((output / "report.json").read_text())
    cell = json.loads((output / "one" / "cell.json").read_text())
    assert report["status"] == "incomplete" and report["cells"] == [cell]
    assert cell["status"] == "timed_out"
    assert cell["cleanup_error"] == {"type": "PermissionError", "phase": phase}
    assert cell["cleanup_confirmed"] is False
    if denied_signal == signal.SIGTERM:
        assert cell["pid"] in cell["remaining_pids"]
    assert signals.count(signal.SIGTERM) == 1
    assert len(launched) == 1 and not (output / "must-not-start").exists()
    assert (output / "one" / "resources.jsonl").read_text().strip()
    assert all((output / "one" / name).is_file() for name in ("stdout.log", "stderr.log"))
    assert "synthetic private exception content" not in json.dumps(report)


def test_group_probe_permission_failure_still_kills_term_resistant_descendant(
        tmp_path, monkeypatch, owned_resource_launchers):
    from benchmarks.long_run_resources import _terminate

    ready = tmp_path / "descendant.ready"
    child_code = ("import os, pathlib, signal, sys, time; "
                  "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                  "pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(10)")
    parent_code = ("import signal, subprocess, sys; "
                   "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                   "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]]).wait()")
    process = subprocess.Popen([sys.executable, "-c", parent_code, child_code, str(ready)],
                               start_new_session=True)
    deadline = time.monotonic() + 2
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ready.exists()
    descendant = psutil.Process(int(ready.read_text()))
    _, original_killpg = owned_resource_launchers
    signals = []

    def deny_probe(pgid, sig):
        assert pgid == process.pid
        signals.append(sig)
        if sig == 0:
            raise PermissionError(errno.EPERM, "synthetic probe detail")
        return original_killpg(pgid, sig)

    monkeypatch.setattr(os, "killpg", deny_probe)
    started = time.monotonic()
    error = _terminate(process, 0.1)
    assert error == {"type": "PermissionError", "phase": "probe_group"}
    assert signals.count(signal.SIGTERM) == 1
    assert signals.count(signal.SIGKILL) == 1
    assert time.monotonic() - started >= 0.1
    assert process.returncode == -signal.SIGKILL
    deadline = time.monotonic() + 2
    while descendant.is_running() and descendant.status() != psutil.STATUS_ZOMBIE and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not descendant.is_running() or descendant.status() == psutil.STATUS_ZOMBIE


@pytest.mark.parametrize("first_sample_fails", [False, True])
def test_sampling_permission_failure_preserves_unknown_cleanup_and_partial_evidence(
        tmp_path, monkeypatch, owned_resource_launchers, first_sample_fails):
    from benchmarks import long_run_resources as resources

    manifest = timeout_manifest(tmp_path)
    output = tmp_path / "evidence"
    original_sample = resources.Sampler.sample

    def denied_sample(sampler):
        if first_sample_fails or not sampler.root.is_running():
            raise PermissionError(errno.EACCES, "synthetic private sampler content")
        return original_sample(sampler)

    monkeypatch.setattr(resources.Sampler, "sample", denied_sample)
    monkeypatch.setattr(sys, "argv", ["long-run-resources", "run", str(manifest), "--output", str(output)])
    assert resources.main() == 1
    report = json.loads((output / "report.json").read_text())
    cell = json.loads((output / "one" / "cell.json").read_text())
    assert report["status"] == "incomplete" and report["cells"] == [cell]
    assert cell["final_sample_error"] == {"type": "PermissionError", "phase": "sample"}
    assert cell["remaining_pids"] is None
    assert cell["sampling_incomplete"] is True and cell["cleanup_confirmed"] is False
    samples = (output / "one" / "resources.jsonl").read_text().splitlines()
    if first_sample_fails:
        assert cell["status"] == "incomplete"
        assert cell["error_type"] == "PermissionError" and cell["error_phase"] == "sample"
        assert cell["minimum_free_bytes"] is None
        assert cell["peaks"]["rss_bytes"] == 0 and samples == []
    else:
        assert cell["status"] == "timed_out"
        assert cell["pid"] in cell["last_observed_pids"]
        assert cell["peaks"]["rss_bytes"] > 0 and samples
    assert len(owned_resource_launchers[0]) == 1 and not (output / "must-not-start").exists()
    assert "synthetic private sampler content" not in json.dumps(report)


def test_final_poll_permission_failure_preserves_unknown_exit_and_stops(
        tmp_path, monkeypatch, owned_resource_launchers):
    from benchmarks import long_run_resources as resources

    manifest = timeout_manifest(tmp_path, timeout=5, wait=0.35)
    output = tmp_path / "evidence"
    # End the real workload without changing its frozen inputs or waiting for
    # the timeout; only the launcher's final observation is denied.
    tracked_launch = subprocess.Popen

    def launch(*args, **kwargs):
        process = tracked_launch(*args, **kwargs)
        if not kwargs.get("start_new_session"):
            return process
        original_wait, original_poll = process.wait, process.poll
        waited = False

        def record_wait(*args, **kwargs):
            nonlocal waited
            code = original_wait(*args, **kwargs)
            waited = True
            return code

        def deny_final_poll():
            if waited:
                raise PermissionError(errno.EACCES, "synthetic final poll detail")
            return original_poll()

        monkeypatch.setattr(process, "wait", record_wait)
        monkeypatch.setattr(process, "poll", deny_final_poll)
        return process

    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr(sys, "argv", ["long-run-resources", "run", str(manifest), "--output", str(output)])
    assert resources.main() == 1
    report = json.loads((output / "report.json").read_text())
    cell = json.loads((output / "one" / "cell.json").read_text())
    assert report["status"] == "incomplete" and report["cells"] == [cell]
    assert cell["status"] == "incomplete" and cell["exit_code"] is None
    assert cell["final_process_error"] == {"type": "PermissionError", "phase": "poll"}
    assert cell["cleanup_confirmed"] is False and cell["remaining_pids"] == []
    assert cell["formal_result"] == {"status": "unavailable", "reason": "cleanup_unconfirmed"}
    assert len(owned_resource_launchers[0]) == 1 and not (output / "must-not-start").exists()
    assert "synthetic final poll detail" not in json.dumps(report)


def test_long_run_label_requires_predeclared_baseline_candidate_c_and_rps_matrix(tmp_path):
    template, *_ = plan(tmp_path)
    value = json.loads(template.read_text())
    value["purpose"] = "24h"
    value["environment_evidence"] = value["datasets"]
    template.write_text(json.dumps(value))
    result = invoke("freeze", template, "--output", tmp_path / "manifest.json")
    assert result.returncode != 0
    assert "24h_matrix" in result.stderr


def test_timeout_escalates_for_descendant_that_ignores_term_after_parent_exits(tmp_path):
    template, _, _, package = plan(tmp_path)
    (package / "__main__.py").write_text(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', "
        "'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(10)'])\n"
        "time.sleep(10)\n"
    )
    value = json.loads(template.read_text())
    value["cells"][0]["timeout_s"] = 0.35
    template.write_text(json.dumps(value))
    manifest = tmp_path / "manifest.json"
    freeze(template, manifest)
    output = tmp_path / "evidence"
    invoke("run", manifest, "--output", output)
    record = json.loads((output / "one" / "cell.json").read_text())
    try:
        assert record["status"] == "timed_out"
        assert record["remaining_pids"] == []
    finally:
        for pid in record["remaining_pids"]:
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass


def test_invalid_yaml_never_echoes_credential_material(tmp_path):
    template, config, *_ = plan(tmp_path)
    sentinel = "private_test_credential_897734"
    config.write_text(f"authorization: [Bearer {sentinel}\n")
    result = invoke("freeze", template, "--output", tmp_path / "manifest.json")
    assert result.returncode != 0
    assert sentinel not in result.stderr + result.stdout


def test_config_changed_during_execution_invalidates_the_evidence(tmp_path):
    template, config, _, package = plan(tmp_path)
    code = (package / "__main__.py").read_text()
    code = code.replace("raise SystemExit(0)",
                        "pathlib.Path(sys.argv[2]).write_text('changed: true\\n')\nraise SystemExit(0)")
    (package / "__main__.py").write_text(code)
    manifest = tmp_path / "manifest.json"
    freeze(template, manifest)
    output = tmp_path / "evidence"
    invoke("run", manifest, "--output", output)
    record = json.loads((output / "one" / "cell.json").read_text())
    assert record["inputs_unchanged"] is False


@pytest.mark.parametrize("quality,schema", [("off", 22), ("rules+judge", 23)])
def test_result_inspection_uses_cell_reader_and_its_exact_public_types(tmp_path, quality, schema):
    from benchmarks.long_run_resources import _formal

    checkout = tmp_path / "version"
    package = checkout / "perf_benchmark" / "plugins" / "saver" / "sqlite"
    package.mkdir(parents=True)
    for parent in (package.parent, package.parent.parent, package.parent.parent.parent):
        (parent / "__init__.py").write_text("")
    # The baseline API intentionally has no quality_summary. Both versions expose
    # mappings for metric_points and summary, not MetricPoint dataclass tuples.
    (package / "__init__.py").write_text(
        "from dataclasses import dataclass\n"
        "from types import SimpleNamespace\n"
        "@dataclass\nclass Quality:\n    status: str = 'pass'\n"
        "class Reader:\n"
        "    def run_ids(self): return ('fixture',)\n"
        "    def run_record(self, run_id): return SimpleNamespace(status='succeeded', started_at='start', finished_at='finish')\n"
        "    def summary(self, run_id): return {'turn_count': 3}\n"
        "    def trials(self, run_id): return ({'trial_id':'trial', 'status':'succeeded', 'turn_count':3},)\n"
        "    def metric_windows(self, *args, **kwargs): return ({'window':'overall','duration_s':2.0},)\n"
        "    def metric_points(self, *args, **kwargs): return {'ttft': {'unit':'s','statistics':{'p99':0.125}}}\n"
        + ("    def quality_summary(self, run_id): return (Quality(),)\n" if quality != "off" else "")
        + "class SQLiteSaver:\n    @staticmethod\n    def open_reader(path): return Reader()\n"
    )
    (package / "archive.py").write_text(
        "def archive_path(path): return path.with_suffix('.archive')\n"
        f"def read_info(path, *, verify, verify_details):\n    assert verify and verify_details\n    return {{'sqlite_schema':{schema}, 'archive_version':1, 'measurement_contract':'fixture'}}\n"
    )
    path = tmp_path / "result.sqlite"
    path.touch()
    cell = {"checkout": str(checkout), "python": sys.executable, "quality": quality}
    report = _formal(path, cell)
    assert report["status"] == "available", report
    assert report["reader_checkout"] == str(checkout)
    assert report["archive"]["sqlite_schema"] == schema
    assert report["runs"][0]["counts"] == {"turn_count": 3}
    assert report["runs"][0]["metrics"]["ttft"]["statistics"]["p99"] == 0.125
    assert report["runs"][0]["trials"][0]["turn_count"] == 3
    assert report["runs"][0]["quality"] == ([{"status": "pass"}] if quality != "off" else [])


def test_quality_mode_matches_production_default_enabled_judge(tmp_path):
    from benchmarks.long_run_resources import _config_conditions
    from perf_benchmark.core.response_quality import QualitySettings

    _, config, *_ = plan(tmp_path)
    value = yaml.safe_load(config.read_text())
    quality = yaml.safe_load((ROOT / "examples/response-quality.yaml").read_text())["response_quality"]
    quality["enabled"] = True
    quality["judge"] = {"endpoint": "http://fixture.invalid/v1/chat/completions", "model": "fixture", "timeout_seconds": 2}
    value["response_quality"] = quality
    config.write_text(yaml.safe_dump(value))
    expected = "+".join(c["checker_id"] for c in QualitySettings.parse(quality).checkers())
    assert expected == "rules+judge"
    assert _config_conditions(config)["quality"] == expected


def test_disk_permission_failure_is_incomplete_not_empty_observed(tmp_path, monkeypatch):
    from benchmarks.long_run_resources import _disk

    def denied(*args, **kwargs):
        raise PermissionError("test directory cannot be read")
    monkeypatch.setattr(os, "scandir", denied)
    assert _disk(tmp_path)["status"] == "read_error"


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
def test_unsampled_orphan_stays_owned_until_group_exit(tmp_path):
    template, _, _, package = plan(tmp_path)
    pid_path = tmp_path / "orphan.pid"
    (package / "__main__.py").write_text(
        "import pathlib, subprocess, sys, time\n"
        "time.sleep(0.05)\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)'])\n"
        f"pathlib.Path({str(pid_path)!r}).write_text(str(child.pid))\n"
    )
    value = json.loads(template.read_text())
    value["sample_interval_s"] = 0.2
    value["cells"][0]["timeout_s"] = 0.7
    template.write_text(json.dumps(value))
    manifest = tmp_path / "manifest.json"
    freeze(template, manifest)
    output = tmp_path / "evidence"
    try:
        invoke("run", manifest, "--output", output)
        record = json.loads((output / "one" / "cell.json").read_text())
        assert record["status"] == "timed_out", record
        assert record["remaining_pids"] == []
        child = psutil.Process(int(pid_path.read_text())) if psutil.pid_exists(int(pid_path.read_text())) else None
        assert child is None or child.status() == psutil.STATUS_ZOMBIE
    finally:
        if pid_path.exists():
            try:
                psutil.Process(int(pid_path.read_text())).kill()
            except psutil.NoSuchProcess:
                pass


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
def test_parent_exit_between_sample_and_poll_cannot_abandon_child(tmp_path, monkeypatch):
    from benchmarks.long_run_resources import Sampler, freeze_manifest, run_cell

    template, _, _, package = plan(tmp_path)
    signal_path, pid_path = tmp_path / "spawn-now", tmp_path / "orphan.pid"
    (package / "__main__.py").write_text(
        "import pathlib, subprocess, sys, time\n"
        f"while not pathlib.Path({str(signal_path)!r}).exists(): time.sleep(0.005)\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)'])\n"
        f"pathlib.Path({str(pid_path)!r}).write_text(str(child.pid))\n"
    )
    value = json.loads(template.read_text())
    value["cells"][0]["timeout_s"] = 0.7
    template.write_text(json.dumps(value))
    frozen = freeze_manifest(template)
    original = Sampler.sample
    def exit_after_sample(sampler):
        sample = original(sampler)
        if not signal_path.exists():
            signal_path.touch()
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if sampler.root.status() == psutil.STATUS_ZOMBIE:
                    break
                time.sleep(0.005)
            assert pid_path.exists()
        return sample
    monkeypatch.setattr(Sampler, "sample", exit_after_sample)
    try:
        record = run_cell(frozen["cells"][0], tmp_path / "cell", 0.05, frozen)
        assert record["status"] == "timed_out", record
        assert record["remaining_pids"] == []
    finally:
        if pid_path.exists():
            try:
                psutil.Process(int(pid_path.read_text())).kill()
            except psutil.NoSuchProcess:
                pass
