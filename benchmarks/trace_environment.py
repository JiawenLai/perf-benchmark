"""Reversible isolation of the verified IDE observer during local Trace benchmarks."""
from __future__ import annotations

import argparse
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import psutil


class QuietEnvironment:
    """Pause only this user's PyCharm ``chatter observe --repo=<root>`` children.

    Process CPU percentages use one logical CPU as 100%. Snapshots cover interval
    deltas of still-live processes; CPU consumed by a process that exits between
    samples is unavailable. All monitoring runs in the benchmark driver process.
    """

    def __init__(self, root: str | Path, *, interval: float = 1.0, pause: bool = True):
        if interval <= 0:
            raise ValueError("sampling interval must be positive")
        self.root = str(Path(root).resolve())
        self.interval = interval
        self.pause = pause
        self.uid = os.getuid()
        self._driver = psutil.Process(os.getpid())
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self._owned = {}
        self._preserved = set()
        self._observed_matches = set()
        self._previous_cpu = {}
        self._previous_sample = None
        self._samples = deque(maxlen=4096)
        self._audit = deque(maxlen=512)
        self._errors = []
        self._scans = self._sample_count = self._audit_count = 0
        self._external_cpu = self._monitor_cpu = self._thread_cpu = 0.0
        self._initial_monitor_cpu = 0.0
        self._started = self._finished = None
        self._driver_start_cpu = self._driver_end_cpu = None
        self._started_at = self._finished_at = None

    @staticmethod
    def _cpu(process):
        values = process.cpu_times()
        return values.user + values.system

    def _action(self, action, pid, created, **details):
        with self._lock:
            self._audit_count += 1
            self._audit.append({"action": action, "pid": pid, "create_time": created,
                                "perf_counter_ns": time.perf_counter_ns(),
                                "elapsed_seconds": time.monotonic() - self._started,
                                **details})

    def _error(self, stage, error):
        with self._lock:
            self._errors.append({"stage": stage, "error": str(error)})

    def _matches(self, process):
        if process.pid == self._driver.pid or process.name().casefold() != "chatter":
            return False
        if any(value != self.uid for value in process.uids()):
            return False
        arguments = process.cmdline()
        if (len(arguments) < 3 or Path(arguments[0]).name != "chatter"
                or arguments[1] != "observe"
                or [value for value in arguments if value.startswith("--repo")]
                != [f"--repo={self.root}"]):
            return False
        parent = process.parent()
        return (parent is not None and parent.name().casefold() == "pycharm"
                and all(value == self.uid for value in parent.uids()))

    def _suspend(self, process):
        try:
            created = process.create_time()
            key = (process.pid, created)
            if key in self._preserved or not self._matches(process):
                return
            # Resolve a fresh Process and repeat the full identity check immediately
            # before signalling. psutil also protects suspend/resume against PID reuse.
            current = psutil.Process(process.pid)
            if current.create_time() != created or not self._matches(current):
                return
            if not self.pause:
                if key not in self._observed_matches:
                    self._observed_matches.add(key)
                    self._action("observe_match", process.pid, created)
                return
            if current.status() in (psutil.STATUS_STOPPED, psutil.STATUS_TRACING_STOP):
                if key not in self._owned:
                    self._preserved.add(key)
                    self._action("preserve_stopped", process.pid, created)
                return
            current.suspend()
            action = "resuspend" if key in self._owned else "suspend"
            self._owned[key] = True
            self._action(action, process.pid, created)
        except psutil.NoSuchProcess:
            return

    def _sample(self):
        cpu_started = time.thread_time()
        try:
            descendants = set()
            for child in self._driver.children(recursive=True):
                try:
                    descendants.add((child.pid, child.create_time()))
                except psutil.NoSuchProcess:
                    continue
            descendants.add((self._driver.pid, self._driver.create_time()))
            current_cpu = {}
            consumers = []
            sampled_ns = time.perf_counter_ns()
            observed = time.monotonic()
            duration = (observed - self._previous_sample
                        if self._previous_sample is not None else None)
            for process in psutil.process_iter(
                    ["pid", "name", "create_time", "cpu_times"], ad_value=None):
                info = process.info
                if (info.get("name") or "").casefold() == "chatter":
                    self._suspend(process)
                values, created = info.get("cpu_times"), info.get("create_time")
                if values is None or created is None:
                    continue
                key = (process.pid, created)
                total = values.user + values.system
                current_cpu[key] = total
                previous = self._previous_cpu.get(key)
                if previous is None or key in descendants or duration is None:
                    continue
                delta = max(0.0, total - previous)
                if delta:
                    consumers.append({"pid": process.pid, "create_time": created,
                                      "name": Path(info.get("name") or "unknown").name,
                                      "cpu_seconds": delta,
                                      "cpu_percent": 100.0 * delta / duration})
            with self._lock:
                self._scans += 1
                if duration is not None:
                    total_external = sum(item["cpu_seconds"] for item in consumers)
                    self._external_cpu += total_external
                    self._sample_count += 1
                    self._samples.append({"elapsed_seconds": observed - self._started,
                                          "perf_counter_ns": sampled_ns,
                                          "scan_ended_perf_counter_ns": time.perf_counter_ns(),
                                          "interval_seconds": duration,
                                          "external_cpu_seconds": total_external,
                                          "consumers": sorted(consumers,
                                              key=lambda item: item["cpu_seconds"],
                                              reverse=True)[:8]})
            self._previous_cpu, self._previous_sample = current_cpu, observed
        finally:
            with self._lock:
                self._monitor_cpu += time.thread_time() - cpu_started

    def _watch(self):
        started = time.thread_time()
        try:
            while not self._stop.wait(self.interval):
                self._sample()
        except Exception as error:
            self._error("monitor", error)
            self._stop.set()
        finally:
            with self._lock:
                self._thread_cpu = time.thread_time() - started

    def start(self):
        if self._started is not None:
            raise RuntimeError("QuietEnvironment can only be started once")
        self._started = time.monotonic()
        self._started_at = datetime.now(timezone.utc).isoformat()
        self._driver_start_cpu = self._cpu(self._driver)
        try:
            self._sample()
        except Exception as error:
            self._error("start", error)
            self.close()
        self._initial_monitor_cpu = self._monitor_cpu
        self._thread = threading.Thread(target=self._watch, name="trace-environment", daemon=True)
        self._thread.start()
        return self

    def close(self):
        if self._started is None:
            return
        if self._finished is None:
            self._stop.set()
            if self._thread is not None:
                self._thread.join()
            for pid, created in self._owned:
                try:
                    current = psutil.Process(pid)
                    if current.create_time() != created:
                        self._action("skip_reused_pid", pid, created)
                    elif current.status() in (psutil.STATUS_STOPPED, psutil.STATUS_TRACING_STOP):
                        current.resume()
                        self._action("resume", pid, created)
                    else:
                        self._action("already_running", pid, created)
                except psutil.NoSuchProcess:
                    self._action("gone", pid, created)
                except Exception as error:
                    self._error(f"restore_pid_{pid}", error)
            self._driver_end_cpu = self._cpu(self._driver)
            self._finished = time.monotonic()
            self._finished_at = datetime.now(timezone.utc).isoformat()
        if self._errors:
            raise RuntimeError(f"benchmark environment failed: {self._errors!r}")

    def report(self):
        now = self._finished or time.monotonic()
        driver_cpu = self._driver_end_cpu if self._finished else self._cpu(self._driver)
        with self._lock:
            return deepcopy({"scope": "current-user PyCharm chatter observe child only",
                             "wrapper_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                             "mode": "quiet" if self.pause else "observe_only",
                             "root": self.root, "uid": self.uid, "driver_pid": self._driver.pid,
                             "started_at": self._started_at, "finished_at": self._finished_at,
                             "elapsed_seconds": (now - self._started
                                 if self._started is not None else 0.0),
                             "interval_seconds": self.interval, "scans": self._scans,
                             "driver_cpu_seconds": (driver_cpu - self._driver_start_cpu
                                 if self._driver_start_cpu is not None else 0.0),
                             "monitor_cpu_seconds": self._monitor_cpu,
                             "monitor_thread_cpu_seconds": (self._thread_cpu if self._finished
                                 else self._monitor_cpu - self._initial_monitor_cpu),
                             "external_cpu_seconds": self._external_cpu,
                             "cpu_sample_scope": "still-live interval deltas; driver descendants excluded",
                             "samples_dropped": self._sample_count - len(self._samples),
                             "samples": list(self._samples),
                             "audit_dropped": self._audit_count - len(self._audit),
                             "audit": list(self._audit), "errors": self._errors})

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            self.close()
        except Exception as error:
            if exc_value is not None:
                raise BaseExceptionGroup("benchmark and environment cleanup failed",
                                         [exc_value, error]) from None
            raise
        return False


def _matching_process(pid, created):
    try:
        current = psutil.Process(pid)
        if (current.create_time() == created and current.is_running()
                and current.status() != psutil.STATUS_ZOMBIE):
            return current
    except psutil.NoSuchProcess:
        pass
    return None


def _terminate_child(child, identity, audit):
    """Let Python unwind nested trial sessions; stop verified survivors if it cannot."""
    descendants = {}
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        owner = _matching_process(*identity) if identity is not None else None
        if owner is not None:
            # Trials create new sessions, so a signal to the driver's group alone
            # cannot stop them. Keep identities before their parent might exit.
            for process in owner.children(recursive=True):
                try:
                    descendants[process.pid] = process.create_time()
                except psutil.NoSuchProcess:
                    pass
            try:
                os.killpg(child.pid, signum)
                audit.append({"action": "signal_owned_group", "pid": child.pid,
                              "create_time": identity[1], "signal": signum})
            except ProcessLookupError:
                pass
        try:
            child.wait(timeout=5)
            break
        except subprocess.TimeoutExpired:
            if signum == signal.SIGKILL:
                raise RuntimeError("owned benchmark child did not exit after SIGKILL")
    survivors = []
    for pid, created in descendants.items():
        current = _matching_process(pid, created)
        if current is not None:
            try:
                current.terminate()
                survivors.append(current)
                audit.append({"action": "terminate_owned_descendant", "pid": pid,
                              "create_time": created})
            except psutil.NoSuchProcess:
                pass
    _, alive = psutil.wait_procs(survivors, timeout=2)
    killed = []
    for process in alive:
        current = _matching_process(process.pid, descendants[process.pid])
        if current is not None:
            try:
                current.kill()
                killed.append(current)
                audit.append({"action": "kill_owned_descendant", "pid": process.pid,
                              "create_time": descendants[process.pid]})
            except psutil.NoSuchProcess:
                pass
    _, alive = psutil.wait_procs(killed, timeout=2)
    remaining = [process.pid for process in alive
                 if _matching_process(process.pid, descendants[process.pid]) is not None]
    if remaining:
        raise RuntimeError(f"owned benchmark descendants did not exit: {remaining}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--observe-only", action="store_true",
                        help="sample the same environment without pausing the verified observer")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("a child command is required after --")
    environment = QuietEnvironment(Path(__file__).resolve().parents[1],
                                   pause=not args.observe_only)
    returncode = 1
    identity = None
    cleanup_audit = []
    try:
        with environment:
            child = subprocess.Popen(command, start_new_session=True)
            try:
                try:
                    identity = child.pid, psutil.Process(child.pid).create_time()
                except psutil.NoSuchProcess:
                    pass
                returncode = child.wait()
            except BaseException as error:
                try:
                    _terminate_child(child, identity, cleanup_audit)
                except BaseException as cleanup_error:
                    environment._error("child_cleanup", cleanup_error)
                    raise BaseExceptionGroup("benchmark interruption and cleanup failed",
                                             [error, cleanup_error]) from None
                raise
    except KeyboardInterrupt:
        returncode = 130
    finally:
        report = environment.report()
        report["child_command"] = {"executable": Path(command[0]).name,
                                   "returncode": returncode, "identity": identity}
        report["child_cleanup"] = cleanup_audit
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Benchmark environment report: {args.report}", file=sys.stderr)
    return returncode if returncode >= 0 else 128 - returncode


if __name__ == "__main__":
    raise SystemExit(main())
