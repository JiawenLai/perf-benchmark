"""Skip OpenSSL's ARM dispatch when this guest cannot execute SVE."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

PROBE = Path("/opt/perf-benchmark/sve-probe")
STAMP = Path("/tmp/perf-benchmark-openssl-armcap")
ELF_AARCH64 = 183


def configure(environ=None, machine=None, probe=PROBE, stamp=STAMP, runner=None):
    environ = os.environ if environ is None else environ
    if "OPENSSL_armcap" in environ:
        return environ["OPENSSL_armcap"]
    machine = os.uname().machine if machine is None else machine
    if machine != "aarch64":
        return None
    if stamp.is_file():
        value = stamp.read_text(encoding="utf-8").strip()
        if value:
            environ["OPENSSL_armcap"] = value
        return value or None
    failed = _sve_faults(probe, runner)
    value = "0" if failed else ""
    try:
        stamp.write_text(value, encoding="utf-8")
    except OSError:
        pass
    if value:
        environ["OPENSSL_armcap"] = value
        print(
            "perf-benchmark: SVE CNTB faulted; OPENSSL_armcap=0 so Paramiko can import",
            file=sys.stderr,
        )
    return value or None


def _sve_faults(probe: Path, runner) -> bool:
    if runner is not None:
        return bool(runner())
    if not _is_aarch64_elf(probe):
        return True
    try:
        completed = subprocess.run([os.fspath(probe)], check=False, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return completed.returncode != 0


def _is_aarch64_elf(path: Path) -> bool:
    try:
        blob = path.read_bytes()[:20]
    except OSError:
        return False
    return len(blob) >= 20 and blob[:4] == b"\x7fELF" and int.from_bytes(blob[18:20], "little") == ELF_AARCH64
