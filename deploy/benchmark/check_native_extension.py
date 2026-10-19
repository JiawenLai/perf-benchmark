"""Fail the image build unless perf_benchmark._native matches the container ELF."""

from __future__ import annotations

import os
from pathlib import Path
import sys

MACHINES = {"x86_64": 62, "aarch64": 183}
TARGETARCH = {"amd64": "x86_64", "arm64": "aarch64"}


def elf_machine(blob: bytes) -> int:
    if len(blob) < 20 or blob[:4] != b"\x7fELF" or blob[4] != 2 or blob[5] != 1:
        raise ValueError("native extension is not a little-endian 64-bit ELF")
    return int.from_bytes(blob[18:20], "little")


def check_extension(blob: bytes, machine: str, targetarch: str) -> None:
    if machine not in MACHINES:
        raise ValueError(f"unsupported container machine {machine}")
    found = elf_machine(blob)
    expected = MACHINES[machine]
    if found != expected:
        raise ValueError(
            f"perf_benchmark._native ELF machine {found} does not match container {machine} "
            f"({expected}); rebuild with deploy.sh so the image platform matches the host"
        )
    if not targetarch:
        return
    if targetarch not in TARGETARCH:
        raise ValueError(f"unsupported TARGETARCH {targetarch}")
    if TARGETARCH[targetarch] != machine:
        raise ValueError(f"TARGETARCH {targetarch} does not match container machine {machine}")


def find_extension(root: Path) -> Path:
    matches = sorted(root.glob("python*/site-packages/perf_benchmark/_native*.so"))
    if len(matches) != 1:
        matches = sorted(root.glob("perf_benchmark/_native*.so"))
    if len(matches) != 1:
        matches = sorted(root.glob("_native*.so"))
    if len(matches) != 1:
        raise ValueError(f"expected one perf_benchmark._native extension under {root}, found {matches}")
    return matches[0]


def main(argv: list[str]) -> None:
    root = Path(argv[1] if len(argv) > 1 else "/opt/venv/lib")
    path = find_extension(root)
    check_extension(path.read_bytes(), os.uname().machine, os.environ.get("TARGETARCH", ""))
    from perf_benchmark import _native

    if _native.now() <= 0:
        raise SystemExit("perf_benchmark._native.now() was not positive")
    print(f"perf_benchmark._native matches {os.uname().machine}: {path.name}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
