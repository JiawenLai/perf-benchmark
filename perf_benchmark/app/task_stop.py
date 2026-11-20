"""Durable stop requests for web tasks, independent of the admitting HTTP worker."""
from contextlib import contextmanager
import os
import signal
from threading import Event, Thread

import psutil

from .task_records import open_artifact_readonly, read_record, stop_requested
from .task_retention import TaskBusyError, recover_task, task_lease


GRACE_SECONDS = 8
TERMINAL = {"succeeded", "failed", "cancelled"}


def request(directory, *, owned):
    with task_lease(directory.parent.parent, directory.name):
        record = read_record(directory)
        if record["status"] in TERMINAL:
            return record["status"]
        # Idempotent, including when another HTTP worker is handling the same click.
        marker = directory / ".stop-requested"
        try:
            with marker.open("x") as stream:
                stream.write("owner" if owned else "child")
        except FileExistsError:
            if marker.is_symlink() or not marker.is_file():
                raise ValueError("invalid task stop marker") from None
        return None


@contextmanager
def watch_request(directory):
    # A child keeps observing its own directory if the web process disappears.
    # Keep filesystem polling and the grace deadline off the benchmark event loop.
    done = Event()

    def watch():
        while not done.wait(0.25):
            if stop_requested(directory):
                with open(directory / ".stop-requested", "rb", opener=open_artifact_readonly) as marker:
                    deliver = marker.read(5) == b"child"
                if deliver:
                    if os.name == "nt":
                        signal.raise_signal(signal.SIGINT)
                    else:
                        os.kill(os.getpid(), signal.SIGINT)
                if not done.wait(GRACE_SECONDS):
                    if os.name == "posix" and os.getpgrp() == os.getpid():
                        os.killpg(os.getpid(), signal.SIGKILL)
                    os._exit(130)
                return

    thread = Thread(target=watch, name="web-task-stop", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def kill_unresponsive_child(directory):
    """A restarted worker has no subprocess handle. Verify live argv and process identity."""
    record = read_record(directory)
    expected = ["--task-id", directory.name, "--task-name", record["name"],
                "--output-database", str(directory / "results.sqlite")]
    for process in psutil.process_iter():
        try:
            args = process.cmdline()
            if len(args) == 11 and args[1:4] == ["-m", "perf_benchmark", "run"] and args[5:] == expected:
                # psutil checks process creation time on kill to guard against PID reuse.
                children = process.children(recursive=True)
                process.kill()
                for child in children:
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                return
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue


def reconcile(directory):
    """Recover the terminal registration only after both child and launcher release ownership."""
    try:
        return recover_task(directory.parent.parent, directory.name) or read_record(directory)["status"]
    except TaskBusyError:
        return None


def view_record(directory):
    record = read_record(directory)
    if record["status"] not in TERMINAL and stop_requested(directory):
        if reconcile(directory) in TERMINAL:
            return read_record(directory)
        return {**record, "status": "stopping"}
    return record
