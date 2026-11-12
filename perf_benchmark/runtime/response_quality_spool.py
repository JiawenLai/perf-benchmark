"""Private, lock-owned temporary answer files. No recovery or re-evaluation."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid


_MARKER = "perf-benchmark-response-quality-v1\n"
_OWNER = re.compile(r"quality-[0-9a-f]{32}")


@contextmanager
def _locked(path, *, blocking=True):
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        yield descriptor
    finally:
        os.close(descriptor)


def cleanup_stale(root):
    """Caller holds root startup lock; never follow links or remove foreign folders."""
    for directory in root.iterdir():
        if not _OWNER.fullmatch(directory.name) or directory.is_symlink() or not directory.is_dir():
            continue
        marker = directory / "owner"
        if marker.is_symlink() or not marker.is_file():
            continue
        with marker.open() as stream:
            if stream.read(64) != _MARKER:
                continue
        try:
            with _locked(directory / "owner.lock", blocking=False):
                shutil.rmtree(directory)
        except BlockingIOError:
            continue


class Spool:
    def __init__(self, settings):
        root = Path(settings.spool_directory or (Path(tempfile.gettempdir()) / "perf-benchmark-quality"))
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _locked(root / ".startup.lock"):
            cleanup_stale(root)
            self.directory = root / ("quality-" + uuid.uuid4().hex)
            self.directory.mkdir(mode=0o700)
            self.owner = os.open(self.directory / "owner.lock", os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(self.owner, fcntl.LOCK_SH)
            (self.directory / "owner").write_text(_MARKER)
        self.settings = settings
        self.files = {}
        self.bytes = 0

    def reserve(self, job, size):
        if len(self.files) >= self.settings.spool_files or self.bytes + size > self.settings.spool_bytes:
            return None
        shard = self.directory / f"{job % 256:02x}"
        shard.mkdir(mode=0o700, exist_ok=True)
        path = shard / f"{job}.part"
        self.files[job] = (path, size)
        self.bytes += size
        return path

    def ready(self, job):
        path, size = self.files[job]
        ready = path.with_suffix(".ready")
        path.replace(ready)
        self.files[job] = (ready, size)
        return ready

    def delete(self, job):
        path, size = self.files[job]
        path.unlink(missing_ok=True)
        del self.files[job]
        self.bytes -= size

    def close(self):
        try:
            shutil.rmtree(self.directory)
        finally:
            os.close(self.owner)
