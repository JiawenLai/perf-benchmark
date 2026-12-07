"""Durable web admission records. Measurement facts stay in the result reader."""
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

from filelock import FileLock
import orjson
import yaml
from .redaction import contains_secret

_DIAGNOSTIC_TAIL_BYTES = 4096


def valid_task_id(identifier):
    return isinstance(identifier, str) and re.fullmatch(r"run-[0-9a-f]{32}", identifier) is not None


def stop_requested(directory):
    return (directory / ".stop-requested").is_file()


def open_artifact_readonly(path, flags):
    if Path(path).is_symlink():
        raise OSError("invalid task artifact")
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))


def read_diagnostic_tail(stream):
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    start = max(0, size - _DIAGNOSTIC_TAIL_BYTES)
    stream.seek(max(0, start - 1))
    tail = stream.read(_DIAGNOSTIC_TAIL_BYTES + bool(start))
    if start:
        # Start at a complete line, even if the byte boundary splits a character.
        tail = tail.partition(b"\n")[2]
    return {"tail": tail.decode("utf-8", errors="ignore"), "tail_truncated": bool(start)}


def write_record(directory, record):
    descriptor, temporary = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(orjson.dumps(record))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / "task.json")
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_record(directory):
    path = directory / "task.json"
    if directory.is_symlink() or path.is_symlink() or not valid_task_id(directory.name):
        raise ValueError("invalid task directory")
    record = orjson.loads(path.read_bytes())
    if not isinstance(record, dict) or record.get("id") != directory.name:
        raise ValueError("task directory identity mismatch")
    return record


def scenario_header(path):
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        scenario = config.get("name")
        metadata = config.get("workbench")
    except (ValueError, AttributeError, yaml.YAMLError):
        scenario = None  # The child reports invalid YAML against the allocated task.
        metadata = None
    if not isinstance(scenario, str) or not scenario.strip():
        scenario = path.stem
    if not scenario.isprintable() or contains_secret(scenario):
        scenario = "场景"
    group = metadata.get("group") if isinstance(metadata, dict) else None
    return scenario, group if group in ("dataset", "generated") else None


def register(root, config_name, path, open_log, active, dataset=None, replay_owner=None):
    from .task_retention import task_lease

    runs = root / "runs"
    runs.mkdir(mode=0o700, exist_ok=True)
    if runs.is_symlink():
        raise ValueError("invalid task root")
    scenario, _ = scenario_header(path)
    if contains_secret(config_name):
        config_name = "场景"
    with FileLock(runs / ".submit.lock", timeout=10):
        while True:
            identifier = "run-" + uuid4().hex
            directory = runs / identifier
            try:
                directory.mkdir(mode=0o700)
                break
            except FileExistsError:
                continue
        short = 8
        while any(p != directory and valid_task_id(p.name) for p in runs.glob(identifier[:4 + short] + "*")):
            short += 1
        now = datetime.now(timezone.utc)
        name = f"{scenario} · {now.astimezone():%Y-%m-%d %H:%M:%S} · {identifier[4:4 + short]}"
        record = dict(id=identifier, name=name, scenario_name=scenario, config=config_name,
                      submitted_at=now.isoformat(), status="starting")
        if dataset is not None:
            record["dataset"] = dataset
        if replay_owner:
            record["replay_owner"] = replay_owner
        lease = task_lease(root, identifier)
        try:
            lease.__enter__()
        except BaseException:
            directory.rmdir()
            raise
        try:
            log, stream = open_log(root, identifier, active)
            try:
                write_record(directory, record)
            except BaseException:
                stream.close()
                log.unlink(missing_ok=True)
                raise
        except BaseException:
            lease.__exit__(None, None, None)
            directory.rmdir()
            raise
        return record, lease, log, stream


def managed_directory(root, identifier):
    if not valid_task_id(identifier):
        return None
    directory = root / "runs" / identifier
    registration = directory / "task.json"
    if (directory.parent.is_symlink() or directory.is_symlink() or registration.is_symlink()
            or not registration.is_file()):
        return None
    return directory
