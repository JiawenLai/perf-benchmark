from collections import deque
import json
import signal
import subprocess
from types import SimpleNamespace

import psutil
import pytest

from benchmarks import trace_environment as environment


class Process:
    def __init__(self, pid, name="chatter", *, uid=501, created=10.0,
                 command=None, parent=None, status=psutil.STATUS_RUNNING, actions=None):
        self.pid, self.label, self.uid = pid, name, uid
        self.created, self.arguments, self.ancestor = created, command or [], parent
        self.state, self.actions = status, actions if actions is not None else []
        self.cpu = 0.0
        self.descendants = []
        self.alive = True
        self.deny_uid = self.deny_resume = False

    @property
    def info(self):
        return {"pid": self.pid, "name": self.label, "create_time": self.created,
                "cpu_times": self.cpu_times()}

    def name(self):
        return self.label

    def uids(self):
        if self.deny_uid:
            raise psutil.AccessDenied(self.pid)
        return self.uid, self.uid, self.uid

    def create_time(self):
        return self.created

    def cmdline(self):
        return self.arguments

    def parent(self):
        return self.ancestor

    def status(self):
        return self.state

    def cpu_times(self):
        return SimpleNamespace(user=self.cpu, system=0.0)

    def children(self, recursive=False):
        assert recursive
        return self.descendants

    def is_running(self):
        return self.alive

    def terminate(self):
        self.actions.append(("terminate", self.pid))

    def kill(self):
        self.actions.append(("kill", self.pid))
        self.alive = False

    def suspend(self):
        self.actions.append(("suspend", self.pid))
        self.state = psutil.STATUS_STOPPED

    def resume(self):
        if self.deny_resume:
            raise psutil.AccessDenied(self.pid)
        self.actions.append(("resume", self.pid))
        self.state = psutil.STATUS_RUNNING


class Thread:
    def __init__(self, *, target, name, daemon):
        self.target = target

    def start(self):
        pass

    def join(self):
        pass


@pytest.fixture
def processes(monkeypatch, tmp_path):
    actions = []
    driver = Process(100, "python", actions=actions)
    parent = Process(200, "PyCharm", actions=actions)
    child = Process(300, command=["/Applications/PyCharm.app/Contents/bin/chatter", "observe",
                                f"--repo={tmp_path}", "--analytics=true"],
                    parent=parent, actions=actions)
    table = {100: driver, 200: parent, 300: child}
    monkeypatch.setattr(environment.os, "getuid", lambda: 501)
    monkeypatch.setattr(environment.os, "getpid", lambda: 100)
    monkeypatch.setattr(environment.psutil, "Process", lambda pid: table[pid])
    monkeypatch.setattr(environment.psutil, "process_iter", lambda *args, **kwargs: list(table.values()))
    monkeypatch.setattr(environment.psutil, "wait_procs", lambda processes, timeout: (processes, []))
    monkeypatch.setattr(environment.threading, "Thread", Thread)
    return SimpleNamespace(root=tmp_path, table=table, driver=driver, parent=parent,
                           child=child, actions=actions)


@pytest.mark.parametrize("change", [
    "different_uid", "different_repo", "different_parent", "different_command",
    "different_executable", "duplicate_repo", "main_app", "stopped",
])
def test_only_verified_running_observer_is_owned(processes, change):
    child = processes.child
    if change == "different_uid":
        child.uid = 0
    elif change == "different_repo":
        child.arguments[2] += "-other"
    elif change == "different_parent":
        processes.parent.label = "securityd"
    elif change == "different_command":
        child.arguments[1] = "run"
    elif change == "different_executable":
        child.arguments[0] = "/bin/another"
    elif change == "duplicate_repo":
        child.arguments.append("--repo=/another/project")
    elif change == "main_app":
        child.label = "PyCharm"
    elif change == "stopped":
        child.state = psutil.STATUS_STOPPED
    with environment.QuietEnvironment(processes.root) as guard:
        assert not processes.actions
    assert not processes.actions
    assert guard.report()["errors"] == []
    if change == "stopped":
        assert guard.report()["audit"][0]["action"] == "preserve_stopped"
        assert child.state == psutil.STATUS_STOPPED


def test_respawn_is_detected_and_both_owned_children_restored(processes, monkeypatch):
    with environment.QuietEnvironment(processes.root) as guard:
        second = Process(301, command=processes.child.arguments, parent=processes.parent,
                         actions=processes.actions)
        processes.table[301] = second
        ticks = deque([False, True])
        monkeypatch.setattr(guard._stop, "wait", lambda interval: ticks.popleft())
        guard._thread.target()
        assert processes.actions == [("suspend", 300), ("suspend", 301)]
    assert processes.actions == [("suspend", 300), ("suspend", 301),
                                 ("resume", 300), ("resume", 301)]
    assert guard.report()["scans"] == 2


def test_reused_pid_is_not_resumed(processes):
    with environment.QuietEnvironment(processes.root) as guard:
        replacement = Process(300, "securityd", created=99.0, actions=processes.actions)
        processes.table[300] = replacement
    assert processes.actions == [("suspend", 300)]
    assert guard.report()["audit"][-1]["action"] == "skip_reused_pid"


def test_observe_only_records_matched_child_without_stopping_it(processes):
    with environment.QuietEnvironment(processes.root, pause=False) as guard:
        assert processes.actions == []
        assert processes.child.state == psutil.STATUS_RUNNING
    assert guard.report()["mode"] == "observe_only"
    assert guard.report()["audit"][0]["action"] == "observe_match"
    assert processes.actions == []


def test_pid_identity_is_rechecked_before_suspend(processes, monkeypatch):
    original = environment.psutil.Process
    lookup_count = 0

    def lookup(pid):
        nonlocal lookup_count
        if pid == 300:
            lookup_count += 1
            return Process(300, "securityd", created=99.0, actions=processes.actions)
        return original(pid)

    monkeypatch.setattr(environment.psutil, "Process", lookup)
    with environment.QuietEnvironment(processes.root):
        assert not processes.actions
    assert lookup_count == 1


def test_observation_failure_restores_owned_processes_and_is_fatal(processes, monkeypatch):
    guard = environment.QuietEnvironment(processes.root).start()
    second = Process(301, command=processes.child.arguments, parent=processes.parent)
    second.deny_uid = True
    processes.table[301] = second
    monkeypatch.setattr(guard._stop, "wait", lambda interval: False)
    guard._thread.target()
    with pytest.raises(RuntimeError, match="monitor"):
        guard.close()
    assert processes.actions == [("suspend", 300), ("resume", 300)]
    assert guard.report()["errors"][0]["stage"] == "monitor"


def test_restore_failure_preserves_original_child_failure(processes):
    with pytest.raises(BaseExceptionGroup) as caught:
        with environment.QuietEnvironment(processes.root) as guard:
            processes.child.deny_resume = True
            raise ValueError("child command failed")
    assert isinstance(caught.value.exceptions[0], ValueError)
    assert isinstance(caught.value.exceptions[1], RuntimeError)
    assert guard.report()["errors"][0]["stage"] == "restore_pid_300"


def test_cpu_snapshot_excludes_driver_and_its_load_generator(processes, monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(environment.time, "monotonic", lambda: clock[0])
    load = Process(400, "benchmark", created=11.0)
    processes.driver.descendants = [load]
    processes.table[400] = load
    with environment.QuietEnvironment(processes.root) as guard:
        processes.parent.cpu = 0.6
        processes.driver.cpu = 0.3
        load.cpu = 0.8
        clock[0] = 11.0
        ticks = deque([False, True])
        monkeypatch.setattr(guard._stop, "wait", lambda interval: ticks.popleft())
        guard._thread.target()
    report = guard.report()
    assert report["external_cpu_seconds"] == pytest.approx(0.6)
    assert report["driver_cpu_seconds"] == pytest.approx(0.3)
    assert report["samples"][0]["consumers"][0]["name"] == "PyCharm"
    assert report["samples"][0]["consumers"][0]["cpu_percent"] == pytest.approx(60.0)
    json.dumps(report)


def test_cli_propagates_child_failure_and_writes_restoration_report(processes, monkeypatch, tmp_path):
    guard = environment.QuietEnvironment(processes.root)
    monkeypatch.setattr(environment, "QuietEnvironment", lambda root, **kwargs: guard)
    processes.table[900] = Process(900, "uv", created=90.0)

    def launch(command, *, start_new_session):
        assert command == ["fake-benchmark", "--rounds", "5"] and start_new_session
        return SimpleNamespace(pid=900, wait=lambda: 7)

    monkeypatch.setattr(environment.subprocess, "Popen", launch)
    path = tmp_path / "environment.json"
    assert environment.main(["--report", str(path), "--", "fake-benchmark", "--rounds", "5"]) == 7
    report = json.loads(path.read_text())
    assert report["child_command"]["returncode"] == 7
    assert report["audit"][-1]["action"] == "resume"


def test_cli_interrupt_allows_python_cleanup_before_resuming(processes, monkeypatch, tmp_path):
    guard = environment.QuietEnvironment(processes.root)
    monkeypatch.setattr(environment, "QuietEnvironment", lambda root, **kwargs: guard)
    processes.table[900] = Process(900, "uv", created=90.0)
    waits = deque([KeyboardInterrupt(), 130])

    def wait(timeout=None):
        item = waits.popleft()
        if isinstance(item, BaseException):
            raise item
        return item

    monkeypatch.setattr(environment.subprocess, "Popen", lambda *args, **kwargs:
                        SimpleNamespace(pid=900, wait=wait))
    monkeypatch.setattr(environment.os, "killpg", lambda pid, signum:
                        processes.actions.append(("killpg", pid, signum)))
    path = tmp_path / "environment.json"
    assert environment.main(["--report", str(path), "--", "fake-benchmark"]) == 130
    assert processes.actions == [("suspend", 300), ("killpg", 900, signal.SIGINT),
                                 ("resume", 300)]
    assert json.loads(path.read_text())["errors"] == []


def test_cli_escalates_and_stops_verified_nested_sessions_before_ide_resume(
        processes, monkeypatch, tmp_path):
    guard = environment.QuietEnvironment(processes.root)
    monkeypatch.setattr(environment, "QuietEnvironment", lambda root, **kwargs: guard)
    owner = Process(900, "uv", created=90.0)
    trial = Process(901, "python", created=91.0, actions=processes.actions)
    reused = Process(902, "old-fixture", created=92.0, actions=processes.actions)
    owner.descendants = [trial, reused]
    processes.table.update({900: owner, 901: trial, 902: reused})
    waits = deque([KeyboardInterrupt(), subprocess.TimeoutExpired("fake", 5),
                   subprocess.TimeoutExpired("fake", 5), 130])

    def wait(timeout=None):
        item = waits.popleft()
        if isinstance(item, BaseException):
            raise item
        processes.table[902] = Process(902, "securityd", created=99.0,
                                       actions=processes.actions)
        return item

    monkeypatch.setattr(environment.subprocess, "Popen", lambda *args, **kwargs:
                        SimpleNamespace(pid=900, wait=wait))
    monkeypatch.setattr(environment.os, "killpg", lambda pid, signum:
                        processes.actions.append(("killpg", pid, signum)))
    queries = []

    def wait_procs(items, timeout):
        queries.append([process.pid for process in items])
        return ([], items) if len(queries) == 1 else (items, [])

    monkeypatch.setattr(environment.psutil, "wait_procs", wait_procs)
    path = tmp_path / "environment.json"
    assert environment.main(["--report", str(path), "--", "fake-benchmark"]) == 130
    assert processes.actions == [("suspend", 300), ("killpg", 900, signal.SIGINT),
                                 ("killpg", 900, signal.SIGTERM),
                                 ("killpg", 900, signal.SIGKILL),
                                 ("terminate", 901), ("kill", 901), ("resume", 300)]
    assert queries == [[901], [901]]
    report = json.loads(path.read_text())
    assert report["child_cleanup"][-1]["pid"] == 901
    assert report["errors"] == []
